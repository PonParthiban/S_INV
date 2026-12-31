import { useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";

import { ConfirmDialog } from "../components/ConfirmDialog";
import { EmptyState, ErrorBanner, LoadingSpinner } from "../components/EmptyState";
import { HouseholdsIcon, PlusIcon, TrashIcon } from "../components/Icons";
import { Modal } from "../components/Modal";
import { useAuth } from "../context/AuthContext";
import { useHouseholds } from "../context/HouseholdContext";
import { useToast } from "../context/ToastContext";
import { getApiErrorMessage } from "../lib/api";
import {
  acceptInvitationById,
  acceptInvitationByToken,
  createHousehold,
  createHouseholdInvitation,
  deleteHousehold,
  listHouseholdInvitations,
  listHouseholdMembers,
  listMyInvitations,
  removeHouseholdMember,
  revokeHouseholdInvitation,
  transferOwnership,
  updateHousehold,
} from "../services/householdService";
import type { HouseholdInvitation, HouseholdMember, UserInvitation } from "../types/api";

export function HouseholdsPage() {
  const { user } = useAuth();
  const {
    households,
    activeHousehold,
    isLoading,
    error,
    setActiveHouseholdId,
    refreshHouseholds,
  } = useHouseholds();
  const toast = useToast();

  const [members, setMembers] = useState<HouseholdMember[]>([]);
  const [membersLoading, setMembersLoading] = useState(false);
  const [membersError, setMembersError] = useState<string | null>(null);
  const membersRequestRef = useRef(0);

  const [createOpen, setCreateOpen] = useState(false);
  const [newName, setNewName] = useState("");
  const [isCreating, setIsCreating] = useState(false);

  const [renameValue, setRenameValue] = useState("");
  const [isRenaming, setIsRenaming] = useState(false);

  const [inviteEmail, setInviteEmail] = useState("");
  const [isInviting, setIsInviting] = useState(false);
  const [inviteError, setInviteError] = useState<string | null>(null);
  const [lastDevToken, setLastDevToken] = useState<string | null>(null);
  const [householdInvites, setHouseholdInvites] = useState<HouseholdInvitation[]>([]);
  const [myInvites, setMyInvites] = useState<UserInvitation[]>([]);
  const [tokenInput, setTokenInput] = useState("");
  const [busyInviteId, setBusyInviteId] = useState<string | null>(null);
  const [isAcceptingToken, setIsAcceptingToken] = useState(false);

  const [removingMember, setRemovingMember] = useState<HouseholdMember | null>(null);
  const [isRemoving, setIsRemoving] = useState(false);

  const [transferTarget, setTransferTarget] = useState<HouseholdMember | null>(null);
  const [isTransferring, setIsTransferring] = useState(false);

  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false);
  const [isDeletingHousehold, setIsDeletingHousehold] = useState(false);

  const isOwner = activeHousehold?.role === "OWNER";

  useEffect(() => {
    setRenameValue(activeHousehold?.name ?? "");
    setInviteEmail("");
    setInviteError(null);
    setLastDevToken(null);
    setMembers([]);
    setMembersError(null);
    setHouseholdInvites([]);
  }, [activeHousehold?.id, activeHousehold?.name]);

  const loadMyInvitations = useCallback(async () => {
    try {
      const list = await listMyInvitations();
      setMyInvites(list);
    } catch {
      // Non-fatal; keep page usable.
    }
  }, []);

  const loadHouseholdInvitations = useCallback(async () => {
    if (!activeHousehold || !isOwner) {
      setHouseholdInvites([]);
      return;
    }
    try {
      const list = await listHouseholdInvitations(activeHousehold.id);
      setHouseholdInvites(list);
    } catch {
      setHouseholdInvites([]);
    }
  }, [activeHousehold, isOwner]);

  useEffect(() => {
    void loadMyInvitations();
  }, [loadMyInvitations]);

  useEffect(() => {
    void loadHouseholdInvitations();
  }, [loadHouseholdInvitations]);

  const loadMembers = useCallback(async () => {
    const requestId = ++membersRequestRef.current;
    if (!activeHousehold) {
      setMembers([]);
      setMembersError(null);
      setMembersLoading(false);
      return;
    }
    setMembersLoading(true);
    setMembersError(null);
    try {
      const list = await listHouseholdMembers(activeHousehold.id);
      if (membersRequestRef.current !== requestId) return;
      setMembers(list);
    } catch (err) {
      if (membersRequestRef.current !== requestId) return;
      setMembers([]);
      setMembersError(getApiErrorMessage(err, "Unable to load household members."));
    } finally {
      if (membersRequestRef.current === requestId) {
        setMembersLoading(false);
      }
    }
  }, [activeHousehold]);

  useEffect(() => {
    void loadMembers();
  }, [loadMembers]);

  const handleCreateHousehold = async (event: FormEvent) => {
    event.preventDefault();
    const trimmed = newName.trim();
    if (!trimmed) return;
    setIsCreating(true);
    try {
      const created = await createHousehold(trimmed);
      await refreshHouseholds(created.id);
      setNewName("");
      setCreateOpen(false);
      toast.success(`Created household "${created.name}".`);
    } catch (err) {
      toast.error(getApiErrorMessage(err, "Unable to create household."));
    } finally {
      setIsCreating(false);
    }
  };

  const handleRename = async (event: FormEvent) => {
    event.preventDefault();
    if (!activeHousehold) return;
    const trimmed = renameValue.trim();
    if (!trimmed || trimmed === activeHousehold.name) return;
    setIsRenaming(true);
    try {
      const updated = await updateHousehold(activeHousehold.id, trimmed);
      await refreshHouseholds(updated.id);
      toast.success(`Renamed household to "${updated.name}".`);
    } catch (err) {
      toast.error(getApiErrorMessage(err, "Unable to rename household."));
    } finally {
      setIsRenaming(false);
    }
  };

  const handleInviteMember = async (event: FormEvent) => {
    event.preventDefault();
    if (!activeHousehold) return;
    const trimmed = inviteEmail.trim();
    if (!trimmed) return;
    setIsInviting(true);
    setInviteError(null);
    setLastDevToken(null);
    try {
      const invite = await createHouseholdInvitation(activeHousehold.id, trimmed);
      setInviteEmail("");
      setLastDevToken(invite.dev_invitation_token ?? null);
      toast.success(
        `Invitation created for ${invite.email}. Email delivery is not configured; invitee can accept in-app or via token.`,
      );
      await loadHouseholdInvitations();
    } catch (err) {
      setInviteError(getApiErrorMessage(err, "Unable to create invitation."));
    } finally {
      setIsInviting(false);
    }
  };

  const handleRevokeInvitation = async (invite: HouseholdInvitation) => {
    setBusyInviteId(invite.id);
    try {
      await revokeHouseholdInvitation(invite.id);
      toast.success(`Revoked invitation for ${invite.email}.`);
      await loadHouseholdInvitations();
    } catch (err) {
      toast.error(getApiErrorMessage(err, "Unable to revoke invitation."));
    } finally {
      setBusyInviteId(null);
    }
  };

  const handleAcceptMyInvitation = async (invite: UserInvitation) => {
    setBusyInviteId(invite.id);
    try {
      const joined = await acceptInvitationById(invite.id);
      toast.success(`Joined "${joined.name}".`);
      await Promise.all([refreshHouseholds(joined.id), loadMyInvitations()]);
    } catch (err) {
      toast.error(getApiErrorMessage(err, "Unable to accept invitation."));
    } finally {
      setBusyInviteId(null);
    }
  };

  const handleAcceptByToken = async (event: FormEvent) => {
    event.preventDefault();
    const trimmed = tokenInput.trim();
    if (!trimmed) return;
    setIsAcceptingToken(true);
    try {
      const joined = await acceptInvitationByToken(trimmed);
      setTokenInput("");
      toast.success(`Joined "${joined.name}".`);
      await Promise.all([refreshHouseholds(joined.id), loadMyInvitations()]);
    } catch (err) {
      toast.error(getApiErrorMessage(err, "Unable to accept invitation token."));
    } finally {
      setIsAcceptingToken(false);
    }
  };

  const handleRemoveMember = async () => {
    if (!activeHousehold || !removingMember) return;
    setIsRemoving(true);
    try {
      await removeHouseholdMember(activeHousehold.id, removingMember.user_id);
      toast.success(`Removed ${removingMember.full_name}.`);
      setRemovingMember(null);
      await loadMembers();
    } catch (err) {
      toast.error(getApiErrorMessage(err, "Unable to remove member."));
    } finally {
      setIsRemoving(false);
    }
  };

  const handleTransferOwnership = async () => {
    if (!activeHousehold || !transferTarget) return;
    setIsTransferring(true);
    try {
      await transferOwnership(activeHousehold.id, transferTarget.user_id);
      toast.success(`Ownership transferred to ${transferTarget.full_name}.`);
      setTransferTarget(null);
      await refreshHouseholds(activeHousehold.id);
      await loadMembers();
    } catch (err) {
      toast.error(getApiErrorMessage(err, "Unable to transfer ownership."));
    } finally {
      setIsTransferring(false);
    }
  };

  const handleDeleteHousehold = async () => {
    if (!activeHousehold) return;
    setIsDeletingHousehold(true);
    try {
      const deletedName = activeHousehold.name;
      await deleteHousehold(activeHousehold.id);
      setDeleteDialogOpen(false);
      await refreshHouseholds();
      toast.success(`Deleted household "${deletedName}".`);
    } catch (err) {
      toast.error(getApiErrorMessage(err, "Unable to delete household."));
    } finally {
      setIsDeletingHousehold(false);
    }
  };

  return (
    <div className="space-y-6">
      <header className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-stone-900">Households</h1>
          <p className="mt-1 text-sm text-stone-500">
            Switch between shared pantries and manage household members.
          </p>
        </div>
        <button
          type="button"
          onClick={() => setCreateOpen(true)}
          className="inline-flex h-11 items-center justify-center gap-2 rounded-xl bg-emerald-700 px-5 text-sm font-semibold text-white shadow-sm transition hover:bg-emerald-800"
        >
          <PlusIcon className="h-4 w-4" />
          New household
        </button>
      </header>

      {error && <ErrorBanner message={error} onRetry={() => void refreshHouseholds()} />}

      {/* Pending Invitations addressed to current user */}
      {(myInvites.length > 0 || households.length === 0) && (
        <section className="space-y-3 rounded-2xl border border-emerald-200/80 bg-emerald-50/40 p-5">
          <div className="flex flex-col gap-1 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <h2 className="text-base font-semibold text-stone-900">Your invitations</h2>
              <p className="text-xs text-stone-600">
                Accept a pending household invitation or paste an invitation token.
              </p>
            </div>
          </div>
          {myInvites.length > 0 && (
            <ul className="space-y-2">
              {myInvites.map((invite) => (
                <li
                  key={invite.id}
                  className="flex flex-col gap-2 rounded-xl border border-emerald-200 bg-white p-3.5 sm:flex-row sm:items-center sm:justify-between"
                >
                  <div>
                    <p className="text-sm font-semibold text-stone-900">{invite.household_name}</p>
                    <p className="text-xs text-stone-500">
                      Expires {new Date(invite.expires_at).toLocaleString()}
                    </p>
                  </div>
                  <button
                    type="button"
                    disabled={busyInviteId === invite.id}
                    onClick={() => void handleAcceptMyInvitation(invite)}
                    className="inline-flex h-9 items-center justify-center rounded-lg bg-emerald-700 px-4 text-xs font-semibold text-white hover:bg-emerald-800 disabled:opacity-50"
                  >
                    {busyInviteId === invite.id ? "Joining…" : "Accept invitation"}
                  </button>
                </li>
              ))}
            </ul>
          )}
          <form onSubmit={handleAcceptByToken} className="flex flex-col gap-2 sm:flex-row">
            <input
              type="text"
              aria-label="Invitation token"
              value={tokenInput}
              onChange={(event) => setTokenInput(event.target.value)}
              placeholder="Paste invitation token…"
              className="h-10 flex-1 rounded-xl border border-stone-200 bg-white px-3.5 text-sm text-stone-900 placeholder:text-stone-400 focus:border-emerald-600 focus:ring-2 focus:ring-emerald-600/20 focus:outline-none"
            />
            <button
              type="submit"
              disabled={isAcceptingToken || !tokenInput.trim()}
              className="inline-flex h-10 items-center justify-center rounded-xl bg-stone-900 px-4 text-sm font-semibold text-white hover:bg-stone-800 disabled:opacity-40"
            >
              {isAcceptingToken ? "Accepting…" : "Join with token"}
            </button>
          </form>
        </section>
      )}

      {isLoading && households.length === 0 ? (
        <LoadingSpinner label="Loading households…" />
      ) : households.length === 0 ? (
        <EmptyState
          icon={<HouseholdsIcon className="h-6 w-6" />}
          title="No households yet"
          description="Create your first household to invite family members or roommates and share grocery lists."
          action={
            <button
              type="button"
              onClick={() => setCreateOpen(true)}
              className="inline-flex h-11 items-center gap-2 rounded-xl bg-emerald-700 px-5 text-sm font-semibold text-white hover:bg-emerald-800"
            >
              <PlusIcon className="h-4 w-4" />
              Create household
            </button>
          }
        />
      ) : (
        <div className="grid gap-5 lg:grid-cols-5">
          {/* Household Selector List */}
          <section className="space-y-2.5 lg:col-span-2">
            <h2 className="px-1 text-xs font-semibold tracking-wider text-stone-400 uppercase">
              Your households
            </h2>
            {households.map((household) => {
              const selected = household.id === activeHousehold?.id;
              return (
                <button
                  key={household.id}
                  type="button"
                  onClick={() => setActiveHouseholdId(household.id)}
                  className={`flex w-full items-center justify-between gap-3 rounded-2xl border p-4 text-left transition ${
                    selected
                      ? "border-emerald-600 bg-emerald-50/60 shadow-sm"
                      : "border-stone-200/80 bg-white hover:border-stone-300"
                  }`}
                >
                  <div className="min-w-0">
                    <p className="truncate text-sm font-semibold text-stone-900">
                      {household.name}
                    </p>
                    <p className="mt-0.5 text-xs text-stone-500">
                      {selected ? "Active pantry" : "Tap to switch"}
                    </p>
                  </div>
                  <span
                    className={`shrink-0 rounded-full px-2.5 py-0.5 text-[11px] font-semibold ring-1 ring-inset ${
                      household.role === "OWNER"
                        ? "bg-emerald-100 text-emerald-800 ring-emerald-200"
                        : "bg-stone-100 text-stone-600 ring-stone-200"
                    }`}
                  >
                    {household.role}
                  </span>
                </button>
              );
            })}
          </section>

          {/* Active Household Details */}
          {activeHousehold && (
            <section className="space-y-5 lg:col-span-3">
              {/* Rename & Delete (Owner only) */}
              <div className="rounded-2xl border border-stone-200/80 bg-white p-5 shadow-sm">
                <div className="flex items-start justify-between gap-3">
                  <div>
                    <h2 className="text-base font-semibold text-stone-900">
                      {activeHousehold.name}
                    </h2>
                    <p className="mt-0.5 text-xs text-stone-500">
                      Your role:{" "}
                      <span className="font-semibold text-stone-700">{activeHousehold.role}</span>
                    </p>
                  </div>
                  {isOwner && (
                    <button
                      type="button"
                      onClick={() => setDeleteDialogOpen(true)}
                      className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-rose-200 bg-rose-50 px-3 text-xs font-semibold text-rose-700 hover:bg-rose-100"
                    >
                      <TrashIcon className="h-3.5 w-3.5" />
                      Delete
                    </button>
                  )}
                </div>

                {isOwner ? (
                  <form onSubmit={handleRename} className="mt-4 flex flex-col gap-2 sm:flex-row">
                    <input
                      type="text"
                      aria-label="Household name"
                      maxLength={120}
                      value={renameValue}
                      onChange={(event) => setRenameValue(event.target.value)}
                      className="h-10 flex-1 rounded-xl border border-stone-200 bg-white px-3.5 text-sm text-stone-900 focus:border-emerald-600 focus:ring-2 focus:ring-emerald-600/20 focus:outline-none"
                    />
                    <button
                      type="submit"
                      disabled={
                        isRenaming ||
                        !renameValue.trim() ||
                        renameValue.trim() === activeHousehold.name
                      }
                      className="inline-flex h-10 items-center justify-center rounded-xl bg-stone-900 px-4 text-sm font-semibold text-white hover:bg-stone-800 disabled:opacity-40"
                    >
                      {isRenaming ? "Saving…" : "Rename"}
                    </button>
                  </form>
                ) : (
                  <p className="mt-3 text-xs text-stone-500">
                    Only household owners can rename, delete, or manage members.
                  </p>
                )}
              </div>

              {/* Members */}
              <div className="rounded-2xl border border-stone-200/80 bg-white p-5 shadow-sm">
                <div className="flex items-center justify-between">
                  <h2 className="text-base font-semibold text-stone-900">Members</h2>
                  <span className="text-xs text-stone-500">{members.length} total</span>
                </div>

                {isOwner && (
                  <form onSubmit={handleInviteMember} className="mt-4 space-y-2">
                    <div className="flex flex-col gap-2 sm:flex-row">
                      <input
                        type="email"
                        required
                        aria-label="Invite email"
                        value={inviteEmail}
                        onChange={(event) => setInviteEmail(event.target.value)}
                        placeholder="Invite member by email…"
                        className="h-10 flex-1 rounded-xl border border-stone-200 bg-stone-50 px-3.5 text-sm text-stone-900 placeholder:text-stone-400 focus:border-emerald-600 focus:bg-white focus:ring-2 focus:ring-emerald-600/20 focus:outline-none"
                      />
                      <button
                        type="submit"
                        disabled={isInviting}
                        className="inline-flex h-10 items-center justify-center rounded-xl bg-emerald-700 px-4 text-sm font-semibold text-white hover:bg-emerald-800 disabled:opacity-50"
                      >
                        {isInviting ? "Inviting…" : "Send invite"}
                      </button>
                    </div>
                    <p className="text-[11px] text-stone-500">
                      Invitees must sign in with that email and explicitly accept before joining.
                      Email delivery is not configured in this build.
                    </p>
                    {lastDevToken && (
                      <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
                        <p className="font-semibold">Development invitation token (email not sent):</p>
                        <code className="mt-1 block break-all font-mono text-[11px] select-all">
                          {lastDevToken}
                        </code>
                      </div>
                    )}
                    {inviteError && (
                      <p role="alert" className="text-xs font-medium text-rose-700">
                        {inviteError}
                      </p>
                    )}
                  </form>
                )}

                {isOwner && householdInvites.filter((i) => i.status === "PENDING").length > 0 && (
                  <div className="mt-4 border-t border-stone-100 pt-4">
                    <h3 className="mb-2 text-xs font-semibold tracking-wider text-stone-400 uppercase">
                      Pending invitations
                    </h3>
                    <ul className="space-y-2">
                      {householdInvites
                        .filter((i) => i.status === "PENDING")
                        .map((invite) => (
                          <li
                            key={invite.id}
                            className="flex flex-col gap-2 rounded-xl bg-stone-50 px-3.5 py-2.5 sm:flex-row sm:items-center sm:justify-between"
                          >
                            <div className="min-w-0">
                              <p className="truncate text-xs font-semibold text-stone-900">
                                {invite.email}
                              </p>
                              <p className="text-[11px] text-stone-500">
                                {invite.status} · expires{" "}
                                {new Date(invite.expires_at).toLocaleString()}
                              </p>
                            </div>
                            <button
                              type="button"
                              disabled={busyInviteId === invite.id}
                              onClick={() => void handleRevokeInvitation(invite)}
                              className="rounded-lg border border-rose-200 bg-white px-2.5 py-1 text-xs font-medium text-rose-700 hover:bg-rose-50 disabled:opacity-50"
                            >
                              {busyInviteId === invite.id ? "Revoking…" : "Revoke"}
                            </button>
                          </li>
                        ))}
                    </ul>
                  </div>
                )}

                <div className="mt-4">
                  {membersError ? (
                    <ErrorBanner message={membersError} onRetry={() => void loadMembers()} />
                  ) : membersLoading ? (
                    <LoadingSpinner label="Loading members…" />
                  ) : (
                    <ul className="divide-y divide-stone-100">
                      {members.map((member) => {
                        const isSelf = member.user_id === user?.id;
                        return (
                          <li
                            key={member.id}
                            className="flex flex-col gap-3 py-3 first:pt-0 last:pb-0 sm:flex-row sm:items-center sm:justify-between"
                          >
                            <div className="flex min-w-0 items-center gap-3">
                              <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-stone-100 text-sm font-semibold text-stone-700">
                                {member.full_name.charAt(0).toUpperCase()}
                              </div>
                              <div className="min-w-0">
                                <p className="truncate text-sm font-semibold text-stone-900">
                                  {member.full_name}{" "}
                                  {isSelf && (
                                    <span className="text-xs font-normal text-stone-400">(you)</span>
                                  )}
                                </p>
                                <p className="truncate text-xs text-stone-500">{member.email}</p>
                              </div>
                            </div>

                            <div className="flex flex-wrap items-center gap-2 sm:justify-end">
                              <span
                                className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ring-1 ring-inset ${
                                  member.role === "OWNER"
                                    ? "bg-emerald-50 text-emerald-700 ring-emerald-200"
                                    : "bg-stone-100 text-stone-600 ring-stone-200"
                                }`}
                              >
                                {member.role}
                              </span>

                              {isOwner && !isSelf && (
                                <>
                                  <button
                                    type="button"
                                    onClick={() => setTransferTarget(member)}
                                    className="rounded-lg border border-stone-200 bg-white px-2.5 py-1 text-xs font-medium text-stone-700 hover:bg-stone-50"
                                  >
                                    Make owner
                                  </button>
                                  <button
                                    type="button"
                                    aria-label={`Remove ${member.full_name}`}
                                    onClick={() => setRemovingMember(member)}
                                    className="rounded-lg border border-rose-200 bg-rose-50 px-2.5 py-1 text-xs font-medium text-rose-700 hover:bg-rose-100"
                                  >
                                    Remove
                                  </button>
                                </>
                              )}
                            </div>
                          </li>
                        );
                      })}
                    </ul>
                  )}
                </div>
              </div>
            </section>
          )}
        </div>
      )}

      {/* Create Household Modal */}
      <Modal
        open={createOpen}
        title="Create household"
        description="You'll be assigned as the owner and can invite others by email."
        onClose={() => setCreateOpen(false)}
      >
        <form onSubmit={handleCreateHousehold} className="space-y-4">
          <div>
            <label
              htmlFor="new-household-name"
              className="mb-1.5 block text-sm font-medium text-stone-700"
            >
              Household name
            </label>
            <input
              id="new-household-name"
              type="text"
              required
              maxLength={120}
              value={newName}
              onChange={(event) => setNewName(event.target.value)}
              placeholder="e.g. Main Kitchen"
              className="h-11 w-full rounded-xl border border-stone-200 bg-white px-3.5 text-sm text-stone-900 placeholder:text-stone-400 focus:border-emerald-600 focus:ring-2 focus:ring-emerald-600/20 focus:outline-none"
            />
          </div>
          <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
            <button
              type="button"
              onClick={() => setCreateOpen(false)}
              className="inline-flex h-10 items-center justify-center rounded-xl border border-stone-200 bg-white px-4 text-sm font-medium text-stone-700 hover:bg-stone-50"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={isCreating || !newName.trim()}
              className="inline-flex h-10 items-center justify-center rounded-xl bg-emerald-700 px-5 text-sm font-semibold text-white hover:bg-emerald-800 disabled:opacity-50"
            >
              {isCreating ? "Creating…" : "Create"}
            </button>
          </div>
        </form>
      </Modal>

      <ConfirmDialog
        open={Boolean(removingMember)}
        title="Remove member?"
        description={`${removingMember?.full_name ?? ""} will lose access to ${activeHousehold?.name ?? "this household"}.`}
        confirmLabel="Remove"
        isBusy={isRemoving}
        onCancel={() => setRemovingMember(null)}
        onConfirm={() => void handleRemoveMember()}
      />

      <ConfirmDialog
        open={Boolean(transferTarget)}
        title="Transfer ownership?"
        description={`${transferTarget?.full_name ?? ""} will become the OWNER of ${activeHousehold?.name ?? "this household"} and your role will change to MEMBER.`}
        confirmLabel="Transfer ownership"
        tone="primary"
        isBusy={isTransferring}
        onCancel={() => setTransferTarget(null)}
        onConfirm={() => void handleTransferOwnership()}
      />

      <ConfirmDialog
        open={deleteDialogOpen}
        title="Delete household?"
        description={`This will permanently delete "${activeHousehold?.name ?? ""}" and all of its inventory items and memberships.`}
        confirmLabel="Delete household"
        isBusy={isDeletingHousehold}
        onCancel={() => setDeleteDialogOpen(false)}
        onConfirm={() => void handleDeleteHousehold()}
      />
    </div>
  );
}
