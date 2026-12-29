"""Rule-based document classification and structured extraction.

Design principles:
- Never invent quantities, prices, dates, or units.
- Preserve ambiguous or incomplete rows and flag them with `needs_review=True`.
- Validate output through Pydantic `ExtractedDocumentData`.
"""
from datetime import date
from decimal import Decimal, InvalidOperation
import re

from app.models.enums import DocumentType, ItemCategory, ItemUnit
from app.schemas.document_import import ExtractedDocumentData, ExtractedItem

_RECEIPT_KEYWORDS = (
    "total",
    "subtotal",
    "sub total",
    "grand total",
    "tax",
    "gst",
    "vat",
    "cgst",
    "sgst",
    "cash",
    "change",
    "receipt",
    "invoice",
    "bill",
    "card",
    "visa",
    "upi",
    "paid",
    "thank you",
    "qty",
    "amount",
    "supermarket",
    "mart",
    "grocer",
    "store",
)

_UNIT_ALIASES: dict[str, ItemUnit] = {
    "pc": ItemUnit.PCS,
    "pcs": ItemUnit.PCS,
    "piece": ItemUnit.PCS,
    "pieces": ItemUnit.PCS,
    "pkt": ItemUnit.PACKETS,
    "pkts": ItemUnit.PACKETS,
    "pack": ItemUnit.PACKETS,
    "packs": ItemUnit.PACKETS,
    "packet": ItemUnit.PACKETS,
    "packets": ItemUnit.PACKETS,
    "g": ItemUnit.G,
    "gm": ItemUnit.G,
    "gms": ItemUnit.G,
    "gram": ItemUnit.G,
    "grams": ItemUnit.G,
    "kg": ItemUnit.KG,
    "kgs": ItemUnit.KG,
    "kilo": ItemUnit.KG,
    "ml": ItemUnit.ML,
    "l": ItemUnit.L,
    "lt": ItemUnit.L,
    "ltr": ItemUnit.L,
    "ltrs": ItemUnit.L,
    "liter": ItemUnit.L,
    "liters": ItemUnit.L,
    "litre": ItemUnit.L,
    "litres": ItemUnit.L,
}

_CURRENCY_PRICE_RE = re.compile(r"(?:[$€£₹]|Rs\.?|INR)?\s*(\d+(?:[.,]\d{2}))\s*$", re.IGNORECASE)
_TOTAL_LINE_RE = re.compile(
    r"^(?:grand\s+total|total\s+amount|amount\s+due|net\s+total|total)\b.*?(?:[$€£₹]|Rs\.?|INR)?\s*(\d+(?:\.\d{1,2})?)\s*$",
    re.IGNORECASE,
)
_ISO_DATE_RE = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")
_DMY_DATE_RE = re.compile(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})\b")
_LIST_PREFIX_RE = re.compile(r"^\s*(?:[-*•\[\]xX✓☑☐]+|\d+[.)])\s+")
_QTY_UNIT_INLINE_RE = re.compile(
    r"\b(\d+(?:\.\d{1,3})?)\s*(pcs?|pieces?|pkts?|packets?|packs?|kgs?|kilo|gms?|grams?|g|ml|ltrs?|litres?|liters?|lt|l)\b",
    re.IGNORECASE,
)
_NOISE_RECEIPT_RE = re.compile(
    r"^(?:sub\s*[- ]?total|total|grand\s+total|net\s+payable|sales\s+tax|service\s+tax|"
    r"state\s+tax|local\s+tax|tax|gst|vat|cgst|sgst|service\s+charge|delivery\s+fee|"
    r"round\s*[- ]?off|rounding|tip|discount|cash|change|card|visa|mastercard|upi|"
    r"balance|amount\s+due|thank\s+you|invoice|receipt|bill\s+no|date|time|tel|phone|"
    r"address|item\s+qty|qty\s+price)",
    re.IGNORECASE,
)
_SEPARATOR_RE = re.compile(r"^[\s\-=*_./:#]+$")
_LEADING_QTY_RE = re.compile(r"^\s*(\d+(?:\.\d{1,3})?)\s*(?:x|X|\*)?\s+(.+)$")
_LEADING_MULT_RE = re.compile(r"^\s*(\d+(?:\.\d{1,3})?)\s*(?:x|X|\*)\s+(.+)$")
_TRAILING_BARE_QTY_RE = re.compile(r"^(.*\S)\s+(\d+(?:\.\d{1,3})?)\s*$")
_NON_QTY_PREFIX_RE = re.compile(r"(?:#|\bno\.?|\breg|\btrans|\bitem|\border|\bbill|\broom|\btable)\s*$", re.IGNORECASE)
_TRAILING_UNIT_RE = re.compile(
    r"\s+\b(pcs?|pieces?|pkts?|packets?|packs?|kgs?|kilo|gms?|grams?|ml|ltrs?|litres?|liters?|lt)\b\s*$",
    re.IGNORECASE,
)
_UNSUPPORTED_UNIT_RE = re.compile(
    r"\b(\d+(?:\.\d{1,3})?)\s*(gal|gallon|gallons|oz|fl\.?\s*oz|lbs?|pounds?|pints?|quarts?|dozen|doz|bottles?|btl|boxes?|cans?|jars?|bags?|trays?)\b",
    re.IGNORECASE,
)
_MAX_PLAUSIBLE_BARE_QTY = Decimal("999")


def _extract_trailing_bare_qty(text: str) -> tuple[str, Decimal | None]:
    match = _TRAILING_BARE_QTY_RE.match(text)
    if not match:
        return text, None
    prefix, raw_qty = match.group(1).strip(), match.group(2)
    if not prefix or not any(ch.isalpha() for ch in prefix):
        return text, None
    if _NON_QTY_PREFIX_RE.search(prefix):
        return text, None
    qty = _safe_decimal(raw_qty)
    if qty is None or qty <= 0 or qty > _MAX_PLAUSIBLE_BARE_QTY:
        return text, None
    return prefix, qty


def _safe_decimal(raw: str | None) -> Decimal | None:
    if not raw:
        return None
    normalized = raw.replace(",", ".")
    try:
        value = Decimal(normalized)
        if not value.is_finite() or value < 0:
            return None
        return value
    except InvalidOperation:
        return None


def _normalize_unit(raw: str | None) -> ItemUnit | None:
    if not raw:
        return None
    return _UNIT_ALIASES.get(raw.strip().lower().rstrip("."))


def _parse_date_from_text(text: str) -> date | None:
    iso = _ISO_DATE_RE.search(text)
    if iso:
        try:
            return date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
        except ValueError:
            pass

    dmy = _DMY_DATE_RE.search(text)
    if dmy:
        first, second, year = int(dmy.group(1)), int(dmy.group(2)), int(dmy.group(3))
        if year < 100:
            year += 2000
        try:
            return date(year, second, first)
        except ValueError:
            # Unambiguous MM/DD/YYYY fallback when first <= 12 and second > 12.
            if first <= 12 and second > 12:
                try:
                    return date(year, first, second)
                except ValueError:
                    pass
    return None


def _guess_category(name: str) -> ItemCategory | None:
    lower = name.lower()
    if any(w in lower for w in ("milk", "cheese", "butter", "yogurt", "curd", "paneer", "cream", "egg")):
        return ItemCategory.DAIRY
    if any(w in lower for w in ("rice", "wheat", "flour", "atta", "oats", "pasta", "bread", "dal", "lentil")):
        return ItemCategory.GRAINS
    if any(w in lower for w in ("apple", "banana", "tomato", "onion", "potato", "spinach", "carrot", "fruit", "veg")):
        return ItemCategory.PRODUCE
    if any(w in lower for w in ("salt", "pepper", "turmeric", "cumin", "masala", "spice", "sugar")):
        return ItemCategory.SPICES
    if any(w in lower for w in ("oil", "ghee")):
        return ItemCategory.OILS
    if any(w in lower for w in ("chip", "biscuit", "cookie", "chocolate", "snack", "nut")):
        return ItemCategory.SNACKS
    if any(w in lower for w in ("juice", "tea", "coffee", "water", "soda", "drink")):
        return ItemCategory.BEVERAGES
    return None


def classify_document(text: str) -> tuple[DocumentType, float]:
    """Classify OCR text as RECEIPT, HANDWRITTEN_LIST, or UNKNOWN with heuristic score."""
    lines = [line.strip() for line in text.splitlines() if line.strip() and not _SEPARATOR_RE.match(line)]
    if not lines:
        return DocumentType.UNKNOWN, 0.0

    lower_text = text.lower()
    receipt_score = 0
    list_score = 0

    keyword_hits = sum(1 for kw in _RECEIPT_KEYWORDS if kw in lower_text)
    receipt_score += min(keyword_hits * 2, 10)

    price_lines = sum(1 for line in lines if _CURRENCY_PRICE_RE.search(line))
    if price_lines >= 2:
        receipt_score += 5
    elif price_lines == 1:
        receipt_score += 2

    if _parse_date_from_text(text) is not None:
        receipt_score += 2

    bullet_lines = sum(1 for line in lines if _LIST_PREFIX_RE.match(line))
    if bullet_lines >= 2:
        list_score += 6
    elif bullet_lines == 1:
        list_score += 3

    short_plain_lines = sum(
        1 for line in lines if len(line.split()) <= 5 and not _CURRENCY_PRICE_RE.search(line)
    )
    if short_plain_lines >= 2 and price_lines == 0:
        list_score += 4

    if receipt_score >= 4 and receipt_score > list_score:
        confidence = min(0.95, 0.5 + receipt_score * 0.04)
        return DocumentType.RECEIPT, round(confidence, 2)
    if list_score >= 3 and list_score >= receipt_score:
        confidence = min(0.9, 0.5 + list_score * 0.04)
        return DocumentType.HANDWRITTEN_LIST, round(confidence, 2)
    return DocumentType.UNKNOWN, 0.3


def extract_receipt_data(text: str, ocr_confidence: float | None = None) -> ExtractedDocumentData:
    lines = [line.strip() for line in text.splitlines() if line.strip() and not _SEPARATOR_RE.match(line)]
    warnings: list[str] = []

    store_name: str | None = None
    for line in lines[:4]:
        if (
            not _NOISE_RECEIPT_RE.search(line)
            and not _CURRENCY_PRICE_RE.search(line)
            and not _parse_date_from_text(line)
            and any(ch.isalpha() for ch in line)
        ):
            store_name = line[:150]
            break

    purchase_date = _parse_date_from_text(text)
    total_amount: Decimal | None = None
    items: list[ExtractedItem] = []

    for line in lines:
        total_match = _TOTAL_LINE_RE.match(line)
        if total_match:
            parsed_total = _safe_decimal(total_match.group(1))
            if parsed_total is not None:
                total_amount = parsed_total
            continue

        if _NOISE_RECEIPT_RE.match(line):
            continue
        if store_name and line == store_name:
            continue
        if _parse_date_from_text(line) and not _CURRENCY_PRICE_RE.search(line):
            continue

        price_match = _CURRENCY_PRICE_RE.search(line)
        if not price_match:
            continue

        line_total = _safe_decimal(price_match.group(1))
        before_price = line[: price_match.start()].strip()
        # Strip optional trailing unit-price / separator tokens like "@ 60.00" or "x 60.00"
        unit_price: Decimal | None = None
        at_match = re.search(r"[@xX]\s*(\d+(?:[.,]\d{2}))\s*$", before_price)
        if at_match:
            unit_price = _safe_decimal(at_match.group(1))
            before_price = before_price[: at_match.start()].strip()

        quantity: Decimal | None = None
        unit: ItemUnit | None = None
        review_reasons: list[str] = []

        # Step A: explicit leading multiplier (e.g., "2 x Milk 1 L" or "2 x Brown Bread packets")
        leading_mult: Decimal | None = None
        mult_match = _LEADING_MULT_RE.match(before_price)
        if mult_match:
            parsed_mult = _safe_decimal(mult_match.group(1))
            if parsed_mult is not None and parsed_mult > 0:
                leading_mult = parsed_mult
                before_price = mult_match.group(2).strip()

        # Check for a trailing bare line quantity (e.g., "Milk 1 gal 2", "Bread 1", "Bananas 3")
        without_trailing, trailing_qty = _extract_trailing_bare_qty(before_price)

        # Step B: supported inline quantity + unit (e.g., "2 L", "1L", "500ml", "5 kg")
        qty_unit_match = _QTY_UNIT_INLINE_RE.search(before_price)
        if qty_unit_match:
            inline_qty = _safe_decimal(qty_unit_match.group(1))
            inline_unit = _normalize_unit(qty_unit_match.group(2))
            if trailing_qty is not None and qty_unit_match.end() <= len(without_trailing):
                # Format like "Milk 1 L 2 $6.98": trailing number is line qty; keep size in name.
                quantity = trailing_qty
                unit = None
                before_price = without_trailing
                review_reasons.append(
                    f"Package size ({qty_unit_match.group(0).strip()}) and quantity ({trailing_qty}) detected; confirm unit"
                )
            elif leading_mult is not None:
                if inline_qty == Decimal("1"):
                    quantity = leading_mult
                    unit = inline_unit
                    before_price = (
                        before_price[: qty_unit_match.start()]
                        + " "
                        + before_price[qty_unit_match.end() :]
                    ).strip()
                else:
                    # e.g., "2 x Oil 500 ml": do not silently multiply pack size.
                    quantity = leading_mult
                    unit = None
                    review_reasons.append(
                        f"Package size ({qty_unit_match.group(0).strip()}) detected; confirm quantity and unit"
                    )
            else:
                if inline_qty is not None and inline_qty > 0:
                    quantity = inline_qty
                unit = inline_unit
                before_price = (
                    before_price[: qty_unit_match.start()]
                    + " "
                    + before_price[qty_unit_match.end() :]
                ).strip()
        else:
            # Step C: no supported inline qty+unit; check trailing bare qty, leading qty,
            # and unsupported units (e.g., "gal") without ever inventing or converting units.
            unsupported_match = _UNSUPPORTED_UNIT_RE.search(before_price)
            if trailing_qty is not None and leading_mult is None:
                quantity = trailing_qty
                before_price = without_trailing
                if unsupported_match:
                    raw_unit = unsupported_match.group(2).strip()
                    review_reasons.append(
                        f"Unsupported unit '{raw_unit}' detected; select a supported unit (pcs, packets, g, kg, ml, L)"
                    )
            elif leading_mult is not None:
                quantity = leading_mult
                trailing_unit_match = _TRAILING_UNIT_RE.search(before_price)
                if trailing_unit_match:
                    unit = _normalize_unit(trailing_unit_match.group(1))
                    before_price = before_price[: trailing_unit_match.start()].strip()
                elif unsupported_match:
                    raw_unit = unsupported_match.group(2).strip()
                    review_reasons.append(
                        f"Unsupported unit '{raw_unit}' detected; select a supported unit (pcs, packets, g, kg, ml, L)"
                    )
            elif unsupported_match:
                parsed_qty = _safe_decimal(unsupported_match.group(1))
                if parsed_qty is not None and parsed_qty > 0:
                    quantity = parsed_qty
                raw_unit = unsupported_match.group(2).strip()
                before_price = (
                    before_price[: unsupported_match.start()]
                    + " "
                    + before_price[unsupported_match.end() :]
                ).strip()
                review_reasons.append(
                    f"Unsupported unit '{raw_unit}' detected; select a supported unit (pcs, packets, g, kg, ml, L)"
                )
            else:
                lead_qty_match = _LEADING_QTY_RE.match(before_price)
                if lead_qty_match:
                    parsed_qty = _safe_decimal(lead_qty_match.group(1))
                    if parsed_qty is not None and parsed_qty > 0:
                        quantity = parsed_qty
                        before_price = lead_qty_match.group(2).strip()
                        trailing_unit_match = _TRAILING_UNIT_RE.search(before_price)
                        if trailing_unit_match:
                            unit = _normalize_unit(trailing_unit_match.group(1))
                            before_price = before_price[: trailing_unit_match.start()].strip()

        name = re.sub(r"\s+", " ", before_price).strip(" -:;,.")
        name = re.sub(r"\s+[@xX]$", "", name).strip()
        if not name or not any(ch.isalpha() for ch in name):
            continue

        if quantity is None and "Quantity not found" not in review_reasons:
            review_reasons.append("Quantity not found")
        if unit is None and not review_reasons:
            review_reasons.append("Unit not detected")
        elif unit is None and all("unit" not in reason.lower() for reason in review_reasons):
            review_reasons.append("Unit not detected")
        if unit_price is None and quantity is not None and line_total is not None and quantity > 0:
            # Leave unit_price None rather than inventing one unless explicitly printed.
            pass

        items.append(
            ExtractedItem(
                name=name[:150],
                category=_guess_category(name),
                quantity=quantity,
                unit=unit,
                unit_price=unit_price,
                line_total=line_total,
                confidence=ocr_confidence,
                needs_review=bool(review_reasons),
                review_reasons=review_reasons,
            )
        )

    if not items:
        warnings.append("No receipt line items were detected automatically. You can add items manually.")
    if purchase_date is None:
        warnings.append("Purchase date was not detected.")
    if total_amount is None:
        warnings.append("Overall receipt total was not detected.")

    return ExtractedDocumentData(
        document_type=DocumentType.RECEIPT,
        store_name=store_name,
        purchase_date=purchase_date,
        total_amount=total_amount,
        items=items,
        overall_confidence=ocr_confidence,
        warnings=warnings,
    )


def extract_handwritten_list_data(
    text: str,
    ocr_confidence: float | None = None,
) -> ExtractedDocumentData:
    lines = [line.strip() for line in text.splitlines() if line.strip() and not _SEPARATOR_RE.match(line)]
    warnings: list[str] = []
    items: list[ExtractedItem] = []

    for raw_line in lines:
        cleaned = _LIST_PREFIX_RE.sub("", raw_line).strip()
        if not cleaned or not any(ch.isalpha() for ch in cleaned):
            continue

        lower_cleaned = cleaned.lower()
        if lower_cleaned in ("grocery list", "shopping list", "groceries", "to buy", "list"):
            continue

        notes: str | None = None
        note_match = re.search(r"\(([^)]{1,120})\)\s*$", cleaned)
        if note_match:
            notes = note_match.group(1).strip()
            cleaned = cleaned[: note_match.start()].strip()

        quantity: Decimal | None = None
        unit: ItemUnit | None = None
        review_reasons: list[str] = []

        qty_unit_match = _QTY_UNIT_INLINE_RE.search(cleaned)
        if qty_unit_match:
            parsed_qty = _safe_decimal(qty_unit_match.group(1))
            if parsed_qty is not None and parsed_qty > 0:
                quantity = parsed_qty
            unit = _normalize_unit(qty_unit_match.group(2))
            cleaned = (
                cleaned[: qty_unit_match.start()] + " " + cleaned[qty_unit_match.end() :]
            ).strip()
        else:
            lead_qty_match = _LEADING_QTY_RE.match(cleaned)
            if lead_qty_match:
                parsed_qty = _safe_decimal(lead_qty_match.group(1))
                if parsed_qty is not None and parsed_qty > 0:
                    quantity = parsed_qty
                    cleaned = lead_qty_match.group(2).strip()

        name = re.sub(r"\s+", " ", cleaned).strip(" -:;,.?")
        if not name or not any(ch.isalpha() for ch in name):
            continue

        if quantity is None:
            review_reasons.append("Quantity not detected")
        if unit is None:
            review_reasons.append("Unit not detected")

        items.append(
            ExtractedItem(
                name=name[:150],
                category=_guess_category(name),
                quantity=quantity,
                unit=unit,
                notes=notes,
                confidence=ocr_confidence,
                needs_review=bool(review_reasons),
                review_reasons=review_reasons,
            )
        )

    if not items:
        warnings.append("No list items were detected automatically. You can add items manually.")

    return ExtractedDocumentData(
        document_type=DocumentType.HANDWRITTEN_LIST,
        items=items,
        overall_confidence=ocr_confidence,
        warnings=warnings,
    )


def extract_structured_data(
    document_type: DocumentType,
    text: str,
    ocr_confidence: float | None = None,
) -> ExtractedDocumentData:
    if document_type == DocumentType.RECEIPT:
        return extract_receipt_data(text, ocr_confidence)
    if document_type == DocumentType.HANDWRITTEN_LIST:
        return extract_handwritten_list_data(text, ocr_confidence)
    return ExtractedDocumentData(
        document_type=DocumentType.UNKNOWN,
        overall_confidence=ocr_confidence,
        warnings=[
            "Document type could not be determined automatically. Choose Receipt or Handwritten List to extract items."
        ],
    )
