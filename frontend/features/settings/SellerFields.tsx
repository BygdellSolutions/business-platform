import type { ReactNode } from "react";

import { DecimalField, SelectField, TextField } from "@/components/ui/Field";
import type { FieldErrors } from "@/lib/api/errors";
import type { DocumentLanguage, Organization, OrganizationUpdate, SellerTextField } from "@/lib/api/types";
import { blankToNull } from "@/lib/forms";

export const SELLER_TEXT_FIELDS: readonly SellerTextField[] = ["phone", "email", "registered_office", "website", "bankgiro", "plusgiro", "iban", "bic"];
export const SELLER_CONTROLS = [...SELLER_TEXT_FIELDS, "payment_terms_days", "reminder_fee", "reminder_days", "approved_for_f_tax", "document_language"] as const;

export const SELLER_LABELS: Record<SellerTextField, string> = {
  phone: "Phone",
  email: "Email",
  registered_office: "Registered office (säte)",
  website: "Website",
  bankgiro: "Bankgiro",
  plusgiro: "Plusgiro",
  iban: "IBAN",
  bic: "BIC",
};

const HINTS: Partial<Record<SellerTextField, string>> = {
  registered_office: "Where a limited company has its registered office (a municipality); printed next to the organization number.",
  iban: "Spaces are fine; it is stored without them.",
  bic: "8 or 11 characters.",
};

export interface SellerState {
  text: Record<SellerTextField, string>;
  payment_terms_days: string;
  reminder_fee: string;
  reminder_days: string;
  approved_for_f_tax: "" | "yes" | "no";
  document_language: "" | DocumentLanguage;
}

export function sellerState(organization: Organization): SellerState {
  return {
    text: Object.fromEntries(SELLER_TEXT_FIELDS.map((field) => [field, organization[field] ?? ""])) as Record<SellerTextField, string>,
    payment_terms_days: organization.payment_terms_days === null ? "" : String(organization.payment_terms_days),
    reminder_fee: organization.reminder_fee,
    reminder_days: String(organization.reminder_days),
    approved_for_f_tax: organization.approved_for_f_tax === null ? "" : organization.approved_for_f_tax ? "yes" : "no",
    document_language: organization.document_language ?? "",
  };
}

/** Only what changed, so a save never overwrites a field it did not touch. Days that are not a whole number go to the
 * backend as typed text, and its validation error is shown next to the field. */
export function sellerChanges(state: SellerState, record: Organization): OrganizationUpdate {
  const body: OrganizationUpdate = {};
  for (const field of SELLER_TEXT_FIELDS) {
    const value = blankToNull(state.text[field].trim());
    if (value !== record[field]) body[field] = value;
  }
  const days = state.payment_terms_days.trim();
  const daysValue = days === "" ? null : /^\d+$/.test(days) ? Number.parseInt(days, 10) : (days as unknown as number);
  if (daysValue !== record.payment_terms_days) body.payment_terms_days = daysValue;
  if (state.reminder_fee.trim() !== record.reminder_fee) body.reminder_fee = state.reminder_fee.trim(); // a decimal string; the backend checks 0 to 60
  const reminderDays = state.reminder_days.trim();
  if (reminderDays !== String(record.reminder_days)) body.reminder_days = /^\d+$/.test(reminderDays) ? Number.parseInt(reminderDays, 10) : (reminderDays as unknown as number); // typed text goes as is: the backend says what is wrong
  const fTax = state.approved_for_f_tax === "" ? null : state.approved_for_f_tax === "yes";
  if (fTax !== record.approved_for_f_tax) body.approved_for_f_tax = fTax;
  const language = state.document_language === "" ? null : state.document_language;
  if (language !== record.document_language) body.document_language = language;
  return body;
}

/** One titled block of the settings form: a clear heading, one line saying what it is for, and a rule above it. */
export function SettingsGroup({ title, description, first = false, children }: { title: string; description?: string; first?: boolean; children: ReactNode }) {
  return (
    <fieldset className={`flex flex-col gap-4 ${first ? "" : "border-t border-zinc-300 pt-6 dark:border-zinc-700"}`}>
      <legend className="float-left w-full pb-1 text-base font-semibold">{title}</legend>
      {description && <p className="text-sm text-secondary">{description}</p>}
      {children}
    </fieldset>
  );
}

/** The seller's details in the order a person thinks of them: how to reach and pay you, how invoices are made out, how they are chased. */
export function SellerFields({ state, onChange, errors }: { state: SellerState; onChange: (state: SellerState) => void; errors: FieldErrors }) {
  const setText = (field: SellerTextField) => (value: string) => onChange({ ...state, text: { ...state.text, [field]: value } });
  return (
    <>
      <SettingsGroup title="Contact and payment details" description="Printed on invoices so the customer knows how to reach you and where to pay.">
        {SELLER_TEXT_FIELDS.map((field) => (
          <TextField key={field} label={SELLER_LABELS[field]} name={field} value={state.text[field]} onChange={setText(field)} error={errors[field]} hint={HINTS[field]} autoComplete="off" />
        ))}
      </SettingsGroup>
      <SettingsGroup title="Invoices" description="How an invoice is made out.">
        <SelectField
          label="Document language"
          name="document_language"
          value={state.document_language}
          onChange={(value) => onChange({ ...state, document_language: value as SellerState["document_language"] })}
          options={[
            { value: "", label: "Not set (English)" },
            { value: "sv", label: "Swedish" },
            { value: "en", label: "English" },
          ]}
          error={errors.document_language}
        />
        <TextField
          label="Payment terms (days)"
          name="payment_terms_days"
          value={state.payment_terms_days}
          onChange={(value) => onChange({ ...state, payment_terms_days: value })}
          error={errors.payment_terms_days}
          hint="An invoice created without a due date is due this many days after its invoice date."
          autoComplete="off"
        />
        <SelectField
          label="Approved for F-tax (F-skatt)"
          name="approved_for_f_tax"
          value={state.approved_for_f_tax}
          onChange={(value) => onChange({ ...state, approved_for_f_tax: value as SellerState["approved_for_f_tax"] })}
          options={[
            { value: "", label: "Not stated" },
            { value: "yes", label: "Yes" },
            { value: "no", label: "No" },
          ]}
          error={errors.approved_for_f_tax}
        />
      </SettingsGroup>
      <SettingsGroup title="Payment reminders" description="What a reminder starts with when you press Send reminder on an unpaid invoice. Both can be changed on each reminder.">
        <TextField
          label="Payment reminder: days to pay (1 – 90)"
          name="reminder_days"
          value={state.reminder_days}
          onChange={(value) => onChange({ ...state, reminder_days: value })}
          error={errors.reminder_days}
          hint="A reminder starts with a new date this many days from today, for example 10, 20 or 30. The date can be changed on each reminder."
          autoComplete="off"
        />
        <DecimalField
          label="Payment reminder fee (0 – 60)"
          name="reminder_fee"
          value={state.reminder_fee}
          onChange={(value) => onChange({ ...state, reminder_fee: value })}
          error={errors.reminder_fee}
          hint="What a payment reminder charges. Set it between 0 (no fee) and 60 kr, the legal maximum in Sweden. A reminder starts with this and can ask for less, never more."
        />
      </SettingsGroup>
    </>
  );
}

/** The same values for someone who may only read them. */
export function sellerRows(organization: Organization): [string, string, string | null][] {
  return [
    ...SELLER_TEXT_FIELDS.map((field): [string, string, string | null] => [field, SELLER_LABELS[field], organization[field]]),
    ["payment_terms_days", "Payment terms (days)", organization.payment_terms_days === null ? null : String(organization.payment_terms_days)],
    ["approved_for_f_tax", "Approved for F-tax", organization.approved_for_f_tax === null ? null : organization.approved_for_f_tax ? "Yes" : "No"],
    ["document_language", "Document language", organization.document_language === "sv" ? "Swedish" : organization.document_language === "en" ? "English" : null],
  ];
}
