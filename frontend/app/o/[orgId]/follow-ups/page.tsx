import Link from "next/link";

import { SECONDARY_LINK } from "@/components/ui/Button";
import { ListFilters } from "@/components/ui/ListFilters";
import { Pagination } from "@/components/ui/Pagination";
import { SortHeader } from "@/components/ui/SortHeader";
import { dueState } from "@/lib/status";
import { FollowUpDone } from "@/features/journal/FollowUpDone";
import { NewJournalEntry } from "@/features/journal/NewJournalEntry";
import { readActiveRole } from "@/lib/active-role";
import type { JournalSummary, Organization } from "@/lib/api/types";
import { formatShortDate } from "@/lib/dates";
import { backendQuery, listHref, pageOf, parseListParams, sortHref } from "@/lib/list-params";
import { canUseJournal } from "@/lib/roles";
import { serverRead } from "@/lib/server-api";
import { formatDay } from "@/lib/timestamps";

const SORTS = ["follow_up", "horse", "owner", "visit", "by"] as const;

/** Every horse waiting for a follow-up, earliest date first. See the backend for what takes a horse off the list. */
export default async function FollowUpsPage({
  params,
  searchParams,
}: {
  params: Promise<{ orgId: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { orgId } = await params;
  const base = `/o/${orgId}`;
  if (!canUseJournal(await readActiveRole(orgId))) {
    return (
      <div className="flex flex-col gap-2" data-testid="journal-not-allowed">
        <h1 className="text-[28px] leading-tight font-semibold tracking-tight">Follow-ups</h1>
        <p>Your role in this organization has no access to the horse journal.</p>
        <Link href={base} className={`${SECONDARY_LINK} self-start`}>
          Back to the dashboard
        </Link>
      </div>
    );
  }

  const list = parseListParams(await searchParams, [], [], {}, SORTS);
  const listBase = `${base}/follow-ups`;
  const [organization, found] = await Promise.all([
    serverRead<Organization>(orgId, "/api/organization"),
    serverRead<JournalSummary[]>(orgId, "/api/journal/follow-ups", backendQuery(list)),
  ]);
  const { rows, hasNext } = pageOf(found);
  const heading = (label: string, key: (typeof SORTS)[number]) => <SortHeader label={label} sortKey={key} current={list.sort} dir={list.dir} href={sortHref(listBase, list, key)} />;

  return (
    <div className="flex flex-col gap-4">
      <h1 className="text-[28px] leading-tight font-semibold tracking-tight">Follow-ups</h1>
      <p className="text-sm text-zinc-600 dark:text-zinc-400">A horse leaves the list when you press Done, or write a journal entry for a visit on or after the date. A newer follow-up date replaces the old one.</p>
      <div className="panel flex flex-col gap-3">
        <ListFilters action={listBase} params={list} activeStatus={false} />
        {rows.length === 0 ? (
          <p data-testid="empty">{list.q ? "No follow-ups match." : "No follow-ups waiting."}</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full max-w-5xl text-left text-sm">
              <thead>
                <tr className="border-b border-zinc-300 dark:border-zinc-700">
                  {heading("Follow-up", "follow_up")}
                  <th className="py-1 pr-4">Status</th>
                  {heading("Horse", "horse")}
                  {heading("Owner", "owner")}
                  {heading("Last visit", "visit")}
                  {heading("By", "by")}
                  <th className="py-1 pr-4">Notes</th>
                  <th className="py-1">
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {rows.map((entry) => {
                  const state = dueState(entry.follow_up_on!, organization.today);
                  return (
                    <tr key={entry.id} data-testid="follow-up-row" className="border-b border-zinc-200 align-top dark:border-zinc-800">
                      <td className="py-1 pr-4 whitespace-nowrap">
                        {formatShortDate(entry.follow_up_on!, organization.today)}
                      </td>
                      <td className="py-1 pr-4 whitespace-nowrap">
                        <span className={`badge ${state.tone}`}>{state.label}</span>
                      </td>
                      <td className="py-1 pr-4">
                        <Link href={`${base}/horses/${entry.horse_id}`} className="underline">
                          {entry.horse_name}
                        </Link>
                      </td>
                      <td className="py-1 pr-4">{entry.owner_name}</td>
                      <td className="py-1 pr-4 whitespace-nowrap">
                        <Link href={`${base}/horses/${entry.horse_id}/journal/${entry.id}`} className="underline">
                          {formatDay(entry.visit_at, organization.timezone)}
                        </Link>
                      </td>
                      <td className="py-1 pr-4">{entry.practitioner_name}</td>
                      <td className="py-1 pr-4 text-zinc-700 dark:text-zinc-300">{entry.preview}</td>
                      <td className="py-1">
                        <div className="flex items-start gap-2 whitespace-nowrap">
                          <NewJournalEntry horseId={entry.horse_id} label="Write entry" variant="secondary" />
                          <FollowUpDone horseId={entry.horse_id} entryId={entry.id} />
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        <Pagination page={list.page} hasNext={hasNext} hrefFor={(page) => listHref(listBase, list, { page })} />
      </div>
    </div>
  );
}
