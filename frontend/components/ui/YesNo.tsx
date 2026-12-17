/** A yes/no value shown anywhere it is read (list column, detail, history): the same badge look as Active / Inactive. */
export function YesNo({ yes }: { yes: boolean }) {
  return <span className={`badge ${yes ? "tone-success" : "tone-neutral"}`}>{yes ? "Yes" : "No"}</span>;
}
