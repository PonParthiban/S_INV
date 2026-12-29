import { api } from "../lib/api";
import type {
  DocumentConfirmPayload,
  DocumentConfirmResponse,
  DocumentImport,
  DocumentImportListResponse,
  DocumentType,
  ExtractedDocumentData,
} from "../types/api";

export async function uploadDocument(householdId: string, file: File): Promise<DocumentImport> {
  const formData = new FormData();
  formData.append("file", file);
  const { data } = await api.post<DocumentImport>(
    `/api/v1/households/${householdId}/document-imports/upload`,
    formData,
    { headers: { "Content-Type": "multipart/form-data" } },
  );
  return data;
}

export async function listDocumentImports(
  householdId: string,
  page = 1,
  pageSize = 20,
  signal?: AbortSignal,
): Promise<DocumentImportListResponse> {
  const { data } = await api.get<DocumentImportListResponse>(
    `/api/v1/households/${householdId}/document-imports`,
    { params: { page, page_size: pageSize }, signal },
  );
  return data;
}

export async function processDocumentImport(
  householdId: string,
  documentId: string,
): Promise<DocumentImport> {
  const { data } = await api.post<DocumentImport>(
    `/api/v1/households/${householdId}/document-imports/${documentId}/process`,
  );
  return data;
}

export async function updateDocumentClassification(
  householdId: string,
  documentId: string,
  documentType: DocumentType,
  reextract = true,
): Promise<DocumentImport> {
  const { data } = await api.patch<DocumentImport>(
    `/api/v1/households/${householdId}/document-imports/${documentId}/classification`,
    { document_type: documentType, reextract },
  );
  return data;
}

export async function updateDocumentExtraction(
  householdId: string,
  documentId: string,
  extractedData: ExtractedDocumentData,
): Promise<DocumentImport> {
  const { data } = await api.patch<DocumentImport>(
    `/api/v1/households/${householdId}/document-imports/${documentId}/extraction`,
    { extracted_data: extractedData },
  );
  return data;
}

export async function confirmDocumentImport(
  householdId: string,
  documentId: string,
  payload: DocumentConfirmPayload,
): Promise<DocumentConfirmResponse> {
  const { data } = await api.post<DocumentConfirmResponse>(
    `/api/v1/households/${householdId}/document-imports/${documentId}/confirm`,
    payload,
  );
  return data;
}

export async function deleteDocumentImport(
  householdId: string,
  documentId: string,
): Promise<void> {
  await api.delete(`/api/v1/households/${householdId}/document-imports/${documentId}`);
}
