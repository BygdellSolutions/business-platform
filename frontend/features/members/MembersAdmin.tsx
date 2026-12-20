"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";

import { useOrgId } from "@/components/shell/org-context";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { Notice } from "@/components/ui/Notice";
import { failureMessage } from "@/features/members/messages";
import { PasswordConfirm } from "@/features/members/PasswordConfirm";
import { apiFetch } from "@/lib/api/client";
import type { ApiResult } from "@/lib/api/errors";
import type { Member, Role } from "@/lib/api/types";
import { ROLE_LABELS, offered } from "@/lib/members";
import { SortHeader } from "@/components/ui/SortHeader";
import type { SortValue } from "@/lib/table-sort";
import { useSortedRows } from "@/lib/use-sorted-rows";

/** What each sortable column sorts by (display only). */
const SORT_COLUMNS: Record<string, (r: Member) => SortValue> = {
  name: (r) => ({ text: r.name }),
  email: (r) => ({ text: r.email }),
  role: (r) => ({ text: r.role }),
};

/**
 * The members of the organization with the actions the current role appears to allow. Presentation only: every
 * change is a request FastAPI decides from fresh rows. After ANY answer (success or refusal) the list is re-read
 * from the server, so a stale screen settles into the current truth; nothing is shown as done before the server
 * said so, and the last-owner rule is the server's.
 */
export function MembersAdmin({ members, actorRole }: { members: Member[]; actorRole: Role }) {
  const orgId = useOrgId();
  const router = useRouter();
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState<{ tone: "info" | "error"; text: string } | null>(null);
  const ownersListed = members.filter((member) => member.role === "owner").length;
  // Making, changing or removing an owner asks for the password first (FastAPI requires it); everything else goes straight through.
  const [asking, setAsking] = useState<{ member: Member; role: Role | null } | null>(null);

  async function run(member: Member, call: () => Promise<ApiResult<unknown>>, done: string) {
    if (busy !== null) return;
    setBusy(member.id);
    setMessage(null);
    const result = await call();
    setMessage(result.ok ? { tone: "info", text: done } : { tone: "error", text: failureMessage(result.error) });
    router.refresh(); // authoritative state again, whatever the answer was
    setBusy(null);
  }

  const changeRole = (member: Member, role: Role, password?: string) =>
    run(member, () => apiFetch(orgId, `/members/${encodeURIComponent(member.id)}`, { method: "PATCH", body: { role, ...(password === undefined ? {} : { password }) } }), `${member.name} is now ${ROLE_LABELS[role].toLowerCase()}.`);
  const remove = (member: Member, password?: string) =>
    run(member, () => apiFetch(orgId, `/members/${encodeURIComponent(member.id)}`, { method: "DELETE", ...(password === undefined ? {} : { body: { password } }) }), `${member.name} was removed from the organization.`);
  const needsPassword = (member: Member, role: Role | null) => member.role === "owner" || role === "owner";
  const askOrRun = (member: Member, role: Role | null) => (needsPassword(member, role) ? setAsking({ member, role }) : role === null ? void remove(member) : void changeRole(member, role));
  async function confirmed(password: string) {
    if (asking === null) return;
    const { member, role } = asking;
    setAsking(null);
    await (role === null ? remove(member, password) : changeRole(member, role, password));
  }

  const sorted = useSortedRows(members, SORT_COLUMNS);
  return (
    <div className="panel flex flex-col gap-4">
      {message && (
        <Notice tone={message.tone} testId="members-message">
          {message.text}
        </Notice>
      )}
      {asking && (
        <PasswordConfirm
          question={
            asking.role === null
              ? `Confirm with your password to remove ${asking.member.name}, an owner.`
              : `Confirm with your password to make ${asking.member.name} ${ROLE_LABELS[asking.role].toLowerCase()}${asking.member.role === "owner" ? " (they are an owner now)" : ""}.`
          }
          busy={busy !== null}
          onConfirm={(password) => void confirmed(password)}
          onCancel={() => setAsking(null)}
        />
      )}
      <div className="overflow-x-auto">
        <table className="w-full max-w-3xl text-left text-sm" data-testid="members-table">
          <thead>
            <tr className="border-b border-zinc-300 dark:border-zinc-700">
              <SortHeader label="Name" {...sorted.header("name")} />
              <SortHeader label="Email" {...sorted.header("email")} />
              <SortHeader label="Role" {...sorted.header("role")} />
              <th className="py-2 font-medium">
                <span className="sr-only">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {sorted.rows.map((member) => {
              const allowed = offered(actorRole, member, ownersListed);
              return (
                <tr key={member.id} data-testid="member-row" data-email={member.email} className="border-b border-zinc-200 dark:border-zinc-800">
                  <td className="py-2 pr-4">
                    {member.name}
                    {member.is_you && <span className="ml-2 text-zinc-500">(you)</span>}
                  </td>
                  <td className="py-2 pr-4">{member.email}</td>
                  <td className="py-2 pr-4">
                    {allowed.roles.length > 0 ? (
                      <select
                        aria-label={`Role of ${member.name}`}
                        value={member.role}
                        disabled={busy !== null}
                        onChange={(event) => askOrRun(member, event.target.value as Role)}
                        className="rounded border border-zinc-400 px-2 py-1 dark:bg-zinc-900"
                        data-testid="member-role"
                      >
                        {/* the current role is always listed, so the control shows the truth even when it cannot be re-chosen */}
                        {[...new Set<Role>([member.role, ...allowed.roles])].map((role) => (
                          <option key={role} value={role}>
                            {ROLE_LABELS[role]}
                          </option>
                        ))}
                      </select>
                    ) : (
                      <span data-testid="member-role-text">{ROLE_LABELS[member.role]}</span>
                    )}
                  </td>
                  <td className="py-2">
                    {allowed.remove && (
                      <ConfirmButton
                        label="Remove"
                        confirmLabel="Remove member"
                        question={`Remove ${member.name} from this organization?`}
                        disabled={busy !== null}
                        onConfirm={() => askOrRun(member, null)}
                        testId="member-remove"
                      />
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
