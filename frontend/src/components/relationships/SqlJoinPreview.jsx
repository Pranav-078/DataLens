import { useMemo, useState } from "react";
import { Check, Clipboard, Code2 } from "lucide-react";
import "./SqlJoinPreview.css";

const quoteIdentifier = value => `"${String(value).replaceAll('"', '""')}"`;

const quoteQualifiedIdentifier = value => String(value)
  .split(".")
  .map(part => quoteIdentifier(part))
  .join(".");

export default function SqlJoinPreview({
  parentTable,
  childTable,
  parentColumns = [],
  childColumns = [],
  status = "inferred"
}) {
  const [joinType, setJoinType] = useState("INNER");
  const [copied, setCopied] = useState(false);

  const pairsAreValid = parentColumns.length > 0
    && parentColumns.length === childColumns.length
    && parentColumns.every(Boolean)
    && childColumns.every(Boolean);

  const sql = useMemo(() => {
    if (!parentTable || !childTable || !pairsAreValid) return "";
    const conditions = parentColumns.map((column, index) =>
      `  p.${quoteIdentifier(column)} = c.${quoteIdentifier(childColumns[index])}`
    ).join("\n  AND ");

    return [
      "SELECT c.*",
      `FROM ${quoteQualifiedIdentifier(parentTable)} AS p`,
      `${joinType} JOIN ${quoteQualifiedIdentifier(childTable)} AS c`,
      `  ON ${conditions.trimStart()}`,
      "LIMIT 100;"
    ].join("\n");
  }, [parentTable, childTable, parentColumns, childColumns, joinType, pairsAreValid]);

  const copySql = async () => {
    if (!sql || !navigator?.clipboard?.writeText) return;
    try {
      await navigator.clipboard.writeText(sql);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };

  if (!parentTable || !childTable) return null;

  return (
    <section className="rel-inspector-section sql-join-preview">
      <div className="sql-join-heading">
        <div>
          <h3><Code2 size={14}/> SQL JOIN preview</h3>
          <p>Generate a starting query from this relationship.</p>
        </div>
        <label className="sql-join-type">
          <span>Join type</span>
          <select value={joinType} onChange={event => { setJoinType(event.target.value); setCopied(false); }}>
            <option value="INNER">INNER</option>
            <option value="LEFT">LEFT</option>
          </select>
        </label>
      </div>
      {pairsAreValid ? (
        <>
          <pre className="sql-join-code"><code>{sql}</code></pre>
          <div className="sql-join-actions">
            <span>{parentColumns.length > 1 ? `${parentColumns.length}-column composite join` : "Single-column join"}</span>
            <button type="button" className="secondary-button" onClick={copySql} disabled={!sql}>
              {copied ? <Check size={13}/> : <Clipboard size={13}/>}
              {copied ? "Copied" : "Copy SQL"}
            </button>
          </div>
        </>
      ) : (
        <p className="sql-join-unavailable">A query cannot be generated because the relationship does not contain a complete, matching set of parent and child columns.</p>
      )}
      <div className="sql-join-caveat">
        {status === "confirmed"
          ? "Based on a user-reviewed relationship. Verify table and column names in your target SQL environment before running it."
          : "This relationship is inferred, not a database constraint. Review its evidence and validate the join results before relying on this query."}
      </div>
    </section>
  );
}
