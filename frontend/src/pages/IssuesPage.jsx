import { useEffect, useState } from "react";
import { ChevronLeft, ChevronRight, Filter, Search, ShieldAlert } from "lucide-react";
import { Link } from "react-router-dom";
import { getVersionIssues, getApiError } from "../services/api";

const PAGE_SIZE = 25;
const EMPTY_COUNTS = { critical: 0, high: 0, medium: 0, low: 0 };

export function IssuesPage({ projectId, versionId }) {
  const [issues, setIssues] = useState([]);
  const [filter, setFilter] = useState("all");
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(1);
  const [totalCount, setTotalCount] = useState(0);
  const [totalCountAll, setTotalCountAll] = useState(0);
  const [totalPages, setTotalPages] = useState(1);
  const [severityCounts, setSeverityCounts] = useState(EMPTY_COUNTS);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!projectId || !versionId) {
      setIssues([]);
      setTotalCount(0);
      setTotalCountAll(0);
      setTotalPages(1);
      setSeverityCounts(EMPTY_COUNTS);
      return undefined;
    }

    let active = true;
    setLoading(true);
    setError("");
    getVersionIssues(projectId, versionId, page, PAGE_SIZE, filter, query)
      .then(response => {
        if (!active) return;
        const data = response.data;
        setIssues(data.issues || []);
        setTotalCount(data.totalCount || 0);
        setTotalCountAll(data.totalCountAll ?? data.totalCount ?? 0);
        const nextTotalPages = data.totalPages || 1;
        setTotalPages(nextTotalPages);
        if (page > nextTotalPages) setPage(nextTotalPages);
        setSeverityCounts(data.severityCounts || EMPTY_COUNTS);
      })
      .catch(err => {
        if (!active) return;
        setIssues([]);
        setTotalCount(0);
        setTotalCountAll(0);
        setTotalPages(1);
        setSeverityCounts(EMPTY_COUNTS);
        setError(getApiError(err));
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => { active = false; };
  }, [projectId, versionId, page, filter, query]);

  const visibleCount = filter === "all" ? totalCountAll : totalCount;

  const changeFilter = nextFilter => {
    setFilter(nextFilter);
    setPage(1);
  };

  const changeQuery = event => {
    setQuery(event.target.value);
    setPage(1);
  };

  return <div className="page-stack">
    <div className="page-heading">
      <div>
        <div className="eyebrow">QUALITY MONITORING</div>
        <h1>Quality issues</h1>
        <p>Investigate detected anomalies and prioritize fixes across your tables.</p>
      </div>
      <div className="heading-stat">
        <strong>{visibleCount.toLocaleString()}</strong>
        <span>{filter === "all" ? "matching findings" : filter + " findings"}</span>
      </div>
    </div>

    {!projectId ? <div className="panel empty-state">
      <div className="empty-illustration"><ShieldAlert size={27}/></div>
      <h3>Your issue register is waiting</h3>
      <p>Import data to run profiling and see quality issues detected by DataLens.</p>
      <Link to="/upload" className="primary-button">Import data</Link>
    </div> : !versionId ? <div className="panel empty-state">
      <div className="empty-illustration"><ShieldAlert size={27}/></div>
      <h3>No dataset version selected</h3>
      <p>Upload a dataset or select a completed version from the Data catalog.</p>
      <Link to="/datasets" className="primary-button">Open data catalog</Link>
    </div> : <>
      <div className="issue-toolbar">
        <div className="search-field">
          <Search size={16}/>
          <input
            placeholder="Search issue type, table or description…"
            value={query}
            onChange={changeQuery}
            maxLength={120}
            aria-label="Search quality issues"
          />
        </div>
        <div className="filter-tabs" role="group" aria-label="Filter issues by severity">
          {["all", "critical", "high", "medium", "low"].map(value => (
            <button
              key={value}
              type="button"
              className={filter === value ? "selected" : ""}
              aria-pressed={filter === value}
              onClick={() => changeFilter(value)}
            >
              {value === "all" ? "All" : value[0].toUpperCase() + value.slice(1)}
              {" "}({value === "all" ? totalCountAll : severityCounts[value]})
            </button>
          ))}
        </div>
      </div>

      {error && <div className="inline-alert" role="alert">{error}</div>}

      <div className="panel issue-table-panel">
        <div className="panel-heading">
          <div>
            <h3>Detected findings</h3>
            <p>{visibleCount.toLocaleString()} matching issues in the selected version</p>
          </div>
          <span className="subtle-chip"><Filter size={12}/> FILTERED VIEW</span>
        </div>

        {loading ? <div className="loading-state">Loading quality issues…</div> :
          issues.length ? <div className="issue-table-list">
            {issues.map(issue => <div className="issue-row" key={issue.id}>
              <span className={"severity-dot " + issue.severity}/>
              <div className="issue-main">
                <strong>{issue.title}</strong>
                <span>{issue.tableName || "Table"}{issue.columnName ? " · " + issue.columnName : ""} · {issue.dimension || "Quality"}</span>
                {issue.description && <p>{issue.description}</p>}
              </div>
              <div className="issue-impact">
                <strong>{Number(issue.affectedRows || 0).toLocaleString()}</strong>
                <span>affected rows</span>
              </div>
              <span className={"severity-label " + issue.severity}>{issue.severity}</span>
            </div>)}
          </div> : <div className="empty-mini">
            {query || filter !== "all" ? "No issues match the current search and severity filter." : "No quality issues have been recorded for this version."}
          </div>
        }

        <div className="issue-pagination">
          <span>Page {Math.min(page, totalPages)} of {totalPages} · {visibleCount.toLocaleString()} results</span>
          <div>
            <button type="button" className="secondary-button" onClick={() => setPage(current => Math.max(1, current - 1))} disabled={loading || page <= 1}>
              <ChevronLeft size={14}/> Previous
            </button>
            <button type="button" className="secondary-button" onClick={() => setPage(current => Math.min(totalPages, current + 1))} disabled={loading || page >= totalPages}>
              Next <ChevronRight size={14}/>
            </button>
          </div>
        </div>
      </div>
    </>}
  </div>;
}
