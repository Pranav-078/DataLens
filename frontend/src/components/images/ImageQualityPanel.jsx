import { useMemo, useState } from "react";
import {
  AlertTriangle, CheckCircle2, Download, FileArchive, Image as ImageIcon,
  LoaderCircle, Trash2, UploadCloud
} from "lucide-react";
import {
  analyzeImageArchive,
  downloadCleanedImageArchive,
  getApiError
} from "../../services/api";
import "./ImageQualityPanel.css";

const MAX_ARCHIVE_BYTES = 50 * 1024 * 1024;

export function ImageQualityPanel() {
  const [archive, setArchive] = useState(null);
  const [dragging, setDragging] = useState(false);
  const [busy, setBusy] = useState(false);
  const [cleaning, setCleaning] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState(null);
  const [selectedPaths, setSelectedPaths] = useState([]);

  const summary = useMemo(() => result ? [
    ["Images", result.image_count],
    ["Valid", result.valid_image_count],
    ["Corrupted", result.corrupted_image_count],
    ["Exact copies to remove", result.exact_duplicate_count],
    ["Similar pairs", result.visually_similar_pairs.length],
    ["Quality warnings", result.issue_count],
  ] : [], [result]);

  function selectArchive(file) {
    setError("");
    setResult(null);
    setSelectedPaths([]);
    if (!file) {
      setArchive(null);
      return;
    }
    if (!file.name.toLowerCase().endsWith(".zip")) {
      setArchive(null);
      setError("Choose a .zip archive containing images.");
      return;
    }
    if (file.size === 0) {
      setArchive(null);
      setError("The selected ZIP archive is empty.");
      return;
    }
    if (file.size > MAX_ARCHIVE_BYTES) {
      setArchive(null);
      setError("Image ZIP archives must be 50 MB or smaller.");
      return;
    }
    setArchive(file);
  }

  async function runAnalysis() {
    if (!archive) return;
    setBusy(true);
    setError("");
    setResult(null);
    setSelectedPaths([]);
    try {
      const response = await analyzeImageArchive(archive);
      setResult(response.data);
    } catch (err) {
      setError(getApiError(err));
    } finally {
      setBusy(false);
    }
  }

  function toggleRemoval(path, checked) {
    setSelectedPaths(current => checked
      ? [...current, path]
      : current.filter(item => item !== path));
  }

  async function downloadCleanedArchive() {
    if (!archive || selectedPaths.length === 0) return;
    const confirmed = window.confirm(
      `Create a new ZIP without ${selectedPaths.length} selected exact duplicate file(s)? The original archive will not be changed.`
    );
    if (!confirmed) return;

    setCleaning(true);
    setError("");
    try {
      const response = await downloadCleanedImageArchive(archive, selectedPaths);
      const url = URL.createObjectURL(response.data);
      const link = document.createElement("a");
      link.href = url;
      link.download = "datalens-cleaned-images.zip";
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (err) {
      setError(getApiError(err));
    } finally {
      setCleaning(false);
    }
  }

  return (
    <section className="panel image-quality-panel">
      <div className="panel-heading">
        <div>
          <h3><ImageIcon size={18} /> Image quality and duplicate analysis</h3>
          <p>Analyze an image ZIP separately from your CSV dataset.</p>
        </div>
        <span className="subtle-chip">OPTIONAL</span>
      </div>

      <div
        className={`image-archive-drop${dragging ? " is-dragging" : ""}`}
        onDragOver={event => { event.preventDefault(); setDragging(true); }}
        onDragLeave={() => setDragging(false)}
        onDrop={event => {
          event.preventDefault();
          setDragging(false);
          selectArchive(event.dataTransfer.files?.[0] || null);
        }}
      >
        <FileArchive size={25} />
        <strong>{archive ? archive.name : "Drop an image ZIP archive here"}</strong>
        <span>or choose a ZIP file from your computer</span>
        <small>JPG, JPEG, PNG, WEBP, BMP, TIF and TIFF · Maximum 50 MB</small>
        <label className="image-file-picker">
          Choose ZIP
          <input
            type="file"
            accept=".zip,application/zip"
            onChange={event => {
              selectArchive(event.target.files?.[0] || null);
              event.target.value = "";
            }}
          />
        </label>
      </div>

      <div className="image-analysis-actions">
        <button type="button" className="primary-button" disabled={!archive || busy || cleaning} onClick={runAnalysis}>
          {busy
            ? <><LoaderCircle size={16} className="spin" /> Analyzing images…</>
            : <><UploadCloud size={16} /> Analyze images</>}
        </button>
        {archive && <span>{(archive.size / 1024 / 1024).toFixed(2)} MB selected</span>}
      </div>

      {error && <div className="inline-alert"><AlertTriangle size={16} />{error}</div>}

      {result && <>
        <div className="image-quality-stats">
          {summary.map(([label, value]) => (
            <div key={label}><strong>{value}</strong><span>{label}</span></div>
          ))}
        </div>

        <div className="image-results-section">
          <div className="image-section-heading">
            <div>
              <h4>Exact duplicate groups</h4>
              <p>These files have identical SHA-256 content hashes.</p>
            </div>
            <span>{result.exact_duplicate_groups.length} group(s)</span>
          </div>

          {result.exact_duplicate_groups.length === 0
            ? <p className="image-empty"><CheckCircle2 size={16} /> No exact duplicate images found.</p>
            : result.exact_duplicate_groups.map(group => {
              const selectedInGroup = group.files.filter(file => selectedPaths.includes(file.filename)).length;
              return (
                <div className="image-duplicate-group" key={group.sha256}>
                  <div className="image-group-heading">
                    <strong>{group.count} identical copies</strong>
                    <span>{group.redundant_count} removable copy/copies</span>
                  </div>
                  <p className="image-keep-hint">Recommended to retain: <b>{group.recommended_keep}</b></p>
                  {group.files.map(file => {
                    const checked = selectedPaths.includes(file.filename);
                    const isLastCopy = !checked && selectedInGroup >= group.files.length - 1;
                    return (
                      <label className="image-duplicate-file" key={file.filename}>
                        <input
                          type="checkbox"
                          checked={checked}
                          disabled={isLastCopy || cleaning}
                          onChange={event => toggleRemoval(file.filename, event.target.checked)}
                        />
                        <span className="image-file-name">{file.filename}</span>
                        <small>{(file.size_bytes / 1024).toFixed(1)} KB</small>
                        {file.filename === group.recommended_keep && <em>Keep recommendation</em>}
                      </label>
                    );
                  })}
                  <small className="image-selection-note">
                    {group.files.length - selectedInGroup} copy/copies will remain in this group.
                  </small>
                </div>
              );
            })}

          {result.exact_duplicate_groups.length > 0 && (
            <div className="image-clean-toolbar">
              <span><b>{selectedPaths.length}</b> exact duplicate copy/copies selected</span>
              <button
                type="button"
                className="primary-button"
                disabled={selectedPaths.length === 0 || cleaning}
                onClick={downloadCleanedArchive}
              >
                {cleaning
                  ? <><LoaderCircle size={16} className="spin" /> Creating ZIP…</>
                  : <><Download size={16} /> Download cleaned ZIP</>}
              </button>
            </div>
          )}
        </div>

        <div className="image-results-section">
          <div className="image-section-heading">
            <div>
              <h4>Visually similar images</h4>
              <p>Perceptual-hash matches are suggestions, not safe deletion candidates.</p>
            </div>
            <span>{result.visually_similar_pairs.length} pair(s)</span>
          </div>
          {result.visually_similar_pairs.length === 0
            ? <p className="image-empty">No visually similar pairs detected.</p>
            : result.visually_similar_pairs.slice(0, 30).map((pair, index) => (
              <div className="image-similar-pair" key={`${pair.file_a}-${pair.file_b}-${index}`}>
                <span>{pair.file_a}</span>
                <span>{pair.file_b}</span>
                <small>pHash distance: {pair.hash_distance}</small>
              </div>
            ))}
        </div>

        <div className="image-results-section">
          <div className="image-section-heading">
            <div>
              <h4>Image quality findings</h4>
              <p>Blur is a heuristic and should be reviewed manually.</p>
            </div>
            <span>{result.issues.length} finding(s)</span>
          </div>
          {result.issues.length === 0
            ? <p className="image-empty"><CheckCircle2 size={16} /> No image quality issues detected.</p>
            : result.issues.slice(0, 40).map((issue, index) => (
              <div className="image-quality-issue" key={`${issue.file}-${issue.type}-${index}`}>
                <AlertTriangle size={15} />
                <div><b>{issue.type.replaceAll("_", " ")}</b><span>{issue.file} — {issue.message}</span></div>
                <small>{issue.severity}</small>
              </div>
            ))}
        </div>

        <p className="muted-note">
          {result.notes?.join(" ")} The original ZIP is never changed; cleaning creates a separate download.
        </p>
      </>}
    </section>
  );
}
