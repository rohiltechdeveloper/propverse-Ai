import { useRef, useState } from 'react';
import {
  CheckCircle2,
  Download,
  FileCheck2,
  Loader2,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  Upload,
} from 'lucide-react';
import { toast } from 'sonner';
import { getRequiredLegalChecklist, LEGAL_VERIFICATION_STATUSES } from '../../constants/domain';
import { propertyService } from '../../services/propertyService';
import { marketplaceService } from '../../services/marketplaceService';
import { AiResultCard } from '../common/AiResultCard';

function normalize(val) {
  return String(val || '').trim().toLowerCase();
}

export function LegalVerificationPanel({ property }) {
  const [uploadedDocs, setUploadedDocs] = useState(() => property?.documents || []);
  const [uploadingKey, setUploadingKey] = useState(null);
  const [running, setRunning] = useState(false);
  const [resuming, setResuming] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [runResult, setRunResult] = useState(null);
  const [trustSummary, setTrustSummary] = useState(null);
  const [loadingTrust, setLoadingTrust] = useState(false);
  const [errorMsg, setErrorMsg] = useState('');
  const fileInputsRef = useRef({});

  const groups = getRequiredLegalChecklist({
    category: property?.propertyType?.toLowerCase().includes('commercial')
      ? 'Commercial'
      : property?.propertyType?.toLowerCase().includes('institutional')
        ? 'Institutional'
        : 'Residential',
    ownershipType: 'sole',
    hasMortgage: false,
  });

  const findMatchingDoc = (checklistDoc) => {
    const labelNorm = normalize(checklistDoc.label);
    const keyNorm = normalize(checklistDoc.key).replace(/_/g, ' ');
    return uploadedDocs.find((d) => {
      const typeNorm = normalize(d.type || d.doc_type);
      const nameNorm = normalize(d.name || d.title);
      return (
        typeNorm === labelNorm ||
        typeNorm === keyNorm ||
        nameNorm.includes(labelNorm) ||
        nameNorm.includes(keyNorm)
      );
    });
  };

  const handleUpload = async (checklistDoc, file) => {
    if (!file || !property?.id) return;
    setUploadingKey(checklistDoc.key);
    setErrorMsg('');
    try {
      const saved = await propertyService.uploadPropertyDocument(property.id, file, {
        title: checklistDoc.label,
        docType: checklistDoc.label,
        documentTypeHint: checklistDoc.key,
      });
      const mapped = {
        id: String(saved.id),
        propertyId: String(saved.property_id ?? property.id),
        name: saved.title || saved.filename || checklistDoc.label,
        filename: saved.filename || file.name,
        type: saved.doc_type || checklistDoc.label,
        updatedAt: saved.created_at ? String(saved.created_at).slice(0, 10) : '',
      };
      setUploadedDocs((prev) => [mapped, ...prev.filter((d) => d.id !== mapped.id)]);
      toast.success(`${checklistDoc.label} uploaded.`);
    } catch (err) {
      const msg = err?.message || `Failed to upload ${checklistDoc.label}.`;
      setErrorMsg(msg);
      toast.error(msg);
    } finally {
      setUploadingKey(null);
      if (fileInputsRef.current[checklistDoc.key]) {
        fileInputsRef.current[checklistDoc.key].value = '';
      }
    }
  };

  const handleDownload = async (doc) => {
    try {
      const blob = await propertyService.downloadPropertyDocument(property.id, doc.id);
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = doc.filename || `${doc.name}.pdf`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      toast.error(err?.message || 'Unable to download document.');
    }
  };

  const handleRunVerification = async () => {
    if (!property?.id) return;
    const documentIds = uploadedDocs
      .map((d) => Number(d.id))
      .filter((n) => Number.isFinite(n) && n > 0);
    if (!documentIds.length) {
      toast.error('Upload at least one property document before running AI verification.');
      return;
    }
    setRunning(true);
    setErrorMsg('');
    try {
      const result = await propertyService.evaluatePropertyVerification(property.id, {
        documentIds,
      });
      setRunResult(result);
      toast.success('AI verification completed.');
    } catch (err) {
      const msg =
        err?.message ||
        'Unable to run AI verification. Ensure the verification agent workflow and checkpoint migration 012 are available on the backend.';
      setErrorMsg(msg);
      toast.error(msg);
    } finally {
      setRunning(false);
    }
  };

  const handleRefreshRun = async () => {
    if (!property?.id || !runResult?.thread_id) return;
    setRefreshing(true);
    setErrorMsg('');
    try {
      const latest = await propertyService.getPropertyVerificationRun(
        property.id,
        runResult.thread_id
      );
      setRunResult(latest);
      toast.success('Verification status refreshed.');
    } catch (err) {
      toast.error(err?.message || 'Unable to refresh verification status.');
    } finally {
      setRefreshing(false);
    }
  };

  const handleResume = async (action) => {
    if (!property?.id || !runResult?.thread_id || !runResult?.job_id) return;
    setResuming(true);
    setErrorMsg('');
    try {
      const updated = await propertyService.resumePropertyVerification(property.id, {
        threadId: runResult.thread_id,
        jobId: runResult.job_id,
        action,
      });
      setRunResult(updated);
      toast.success(`Verification action "${action}" submitted.`);
    } catch (err) {
      toast.error(err?.message || 'Unable to submit review decision.');
    } finally {
      setResuming(false);
    }
  };

  const handleLoadTrustSummary = async () => {
    if (!property?.id) return;
    setLoadingTrust(true);
    setErrorMsg('');
    try {
      const data = await marketplaceService.getPropertyTrustSummary(property.id);
      setTrustSummary(data);
      toast.success('Property Trust AI summary loaded.');
    } catch (err) {
      toast.error(err?.message || 'Property Trust AI summary unavailable yet.');
    } finally {
      setLoadingTrust(false);
    }
  };

  const uploadedStatus = LEGAL_VERIFICATION_STATUSES.uploaded;
  const notUploadedStatus = LEGAL_VERIFICATION_STATUSES.not_uploaded;

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-3 rounded-xl border border-amber-200 bg-amber-50/70 p-3.5 text-xs text-amber-900 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-start gap-2.5">
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" />
          <div>
            <p className="font-semibold">Automated AI Screening Only (DLD / Dubai)</p>
            <p className="mt-0.5">
              Powered by the Five-Agent Document Verification workflow. Checks owner names, Title Deed / Oqood details, Makani, and missing documents. Results are <strong>not guaranteed legal title verification</strong>; flagged cases route to Manual Legal Review.
            </p>
          </div>
        </div>
        <div className="flex flex-wrap shrink-0 items-center gap-2">
          <button
            type="button"
            onClick={handleLoadTrustSummary}
            disabled={loadingTrust}
            className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-[#0F2442]/20 bg-white px-3 py-2 text-xs font-semibold text-[#0F2442] hover:bg-[#F8FAFC] disabled:opacity-50"
          >
            {loadingTrust ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <FileCheck2 className="h-3.5 w-3.5 text-[#059669]" />}
            Trust Summary
          </button>
          <button
            type="button"
            onClick={handleRunVerification}
            disabled={running || uploadedDocs.length === 0}
            className="inline-flex shrink-0 items-center justify-center gap-1.5 rounded-lg bg-[#0F2442] px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-[#1a3a63] disabled:cursor-not-allowed disabled:opacity-50"
          >
            {running ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Sparkles className="h-3.5 w-3.5 text-[#34D399]" />
            )}
            {running ? 'Verifying…' : 'Run AI Verification'}
          </button>
        </div>
      </div>

      {trustSummary && (
        <AiResultCard
          title="Read-Only Property Trust AI Summary"
          data={trustSummary}
          onClose={() => setTrustSummary(null)}
        />
      )}

      {errorMsg && (
        <div className="rounded-xl border border-red-200 bg-red-50 px-3.5 py-2.5 text-xs text-red-800">
          {errorMsg}
        </div>
      )}

      {runResult && (
        <div className="rounded-xl border border-[#E5E7EB] bg-white p-4 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <p className="text-xs font-bold uppercase tracking-wide text-[#0F2442]">
                Latest AI Verification Run
              </p>
              <p className="mt-0.5 text-[11px] text-[#64748B]">
                Thread: <span className="font-mono">{runResult.thread_id}</span>
              </p>
            </div>
            <button
              type="button"
              onClick={handleRefreshRun}
              disabled={refreshing}
              className="inline-flex items-center gap-1 rounded-lg border border-[#E5E7EB] px-2.5 py-1.5 text-[11px] font-medium text-[#0F2442] hover:bg-[#F8FAFC]"
            >
              <RefreshCw className={`h-3 w-3 ${refreshing ? 'animate-spin' : ''}`} />
              Refresh
            </button>
          </div>

          <div className="grid gap-2 text-xs sm:grid-cols-4">
            <div className="rounded-lg bg-[#FBF9FC] p-2.5">
              <p className="text-[10px] uppercase text-[#64748B]">Workflow Status</p>
              <p className="mt-0.5 font-semibold text-[#0F172A]">{runResult.workflow_status}</p>
            </div>
            <div className="rounded-lg bg-[#FBF9FC] p-2.5">
              <p className="text-[10px] uppercase text-[#64748B]">Publication Decision</p>
              <p className="mt-0.5 font-semibold text-[#0F172A]">{runResult.publication_decision}</p>
            </div>
            <div className="rounded-lg bg-[#FBF9FC] p-2.5">
              <p className="text-[10px] uppercase text-[#64748B]">Risk Score / Level</p>
              <p
                className={`mt-0.5 font-semibold uppercase ${
                  runResult.risk_summary?.overall_risk_level === 'high' ||
                  runResult.risk_summary?.overall_risk_level === 'critical'
                    ? 'text-[#DC2626]'
                    : runResult.risk_summary?.overall_risk_level === 'medium'
                      ? 'text-amber-700'
                      : 'text-[#059669]'
                }`}
              >
                {runResult.risk_summary?.risk_score !== undefined
                  ? `${runResult.risk_summary.risk_score} (${runResult.risk_summary.overall_risk_level || 'unknown'})`
                  : runResult.risk_summary?.overall_risk_level || '—'}
              </p>
            </div>
            <div className="rounded-lg bg-[#FBF9FC] p-2.5">
              <p className="text-[10px] uppercase text-[#64748B]">Published</p>
              <p className="mt-0.5 font-semibold text-[#0F172A]">
                {runResult.is_published ? 'Yes' : 'No'}
              </p>
            </div>
          </div>

          {Array.isArray(runResult.risk_summary?.cross_verification_discrepancies) &&
            runResult.risk_summary.cross_verification_discrepancies.length > 0 && (
              <div className="rounded-lg border border-red-200 bg-red-50/70 p-3 text-xs space-y-1.5">
                <p className="font-bold text-[#DC2626]">
                  Document Mismatches Found ({runResult.risk_summary.cross_verification_discrepancies.length})
                </p>
                <ul className="list-disc pl-4 space-y-1 text-red-900">
                  {runResult.risk_summary.cross_verification_discrepancies.map((item, idx) => (
                    <li key={idx}>
                      {typeof item === 'string'
                        ? item
                        : item.description || item.summary || item.message || JSON.stringify(item)}
                    </li>
                  ))}
                </ul>
              </div>
            )}

          {Array.isArray(runResult.risk_summary?.missing_documents) &&
            runResult.risk_summary.missing_documents.length > 0 && (
              <div className="rounded-lg border border-amber-200 bg-amber-50/70 p-3 text-xs space-y-1">
                <p className="font-bold text-amber-900">Missing Mandatory Documents</p>
                <div className="flex flex-wrap gap-1.5">
                  {runResult.risk_summary.missing_documents.map((m) => (
                    <span
                      key={m}
                      className="rounded-md border border-amber-300 bg-white px-2 py-0.5 text-[11px] font-medium text-amber-900"
                    >
                      {m}
                    </span>
                  ))}
                </div>
              </div>
            )}

          {Array.isArray(runResult.risk_summary?.decision_reasons) &&
            runResult.risk_summary.decision_reasons.length > 0 && (
              <div className="rounded-lg border border-[#E5E7EB] bg-[#FBF9FC] p-3 text-xs space-y-1">
                <p className="font-bold text-[#0F2442]">Why Flagged / Blocked</p>
                <ul className="list-disc pl-4 space-y-0.5 text-[#334155]">
                  {runResult.risk_summary.decision_reasons.map((r, idx) => (
                    <li key={idx}>{r}</li>
                  ))}
                </ul>
              </div>
            )}

          {Array.isArray(runResult.risk_summary?.document_verification_results) &&
            runResult.risk_summary.document_verification_results.length > 0 && (
              <div className="rounded-lg border border-[#E5E7EB] bg-white p-3 text-xs space-y-2">
                <p className="font-bold text-[#0F2442]">Per-Document Check Results</p>
                <div className="divide-y divide-[#E5E7EB]">
                  {runResult.risk_summary.document_verification_results.map((docRes, idx) => {
                    const matchedUploaded = uploadedDocs.find(
                      (u) => `PDOC-${u.id}` === docRes.document_id
                    );
                    return (
                      <div
                        key={docRes.document_id || idx}
                        className="flex flex-wrap items-center justify-between gap-2 py-1.5"
                      >
                        <span className="font-medium text-[#0F172A]">
                          {matchedUploaded?.name || docRes.document_id}
                          {matchedUploaded?.filename ? ` (${matchedUploaded.filename})` : ''}
                        </span>
                        <div className="flex flex-wrap items-center gap-1.5 text-[10px] font-semibold">
                          <span className="rounded bg-slate-100 px-2 py-0.5 text-slate-700">
                            Type: {docRes.document_type || 'unknown'}
                          </span>
                          <span
                            className={`rounded px-2 py-0.5 ${
                              docRes.ocr_status === 'success' || docRes.ocr_status === 'completed'
                                ? 'bg-emerald-50 text-[#059669]'
                                : 'bg-red-50 text-[#DC2626]'
                            }`}
                          >
                            OCR: {docRes.ocr_status || 'unknown'}
                          </span>
                          <span
                            className={`rounded px-2 py-0.5 ${
                              docRes.verified
                                ? 'bg-emerald-50 text-[#059669]'
                                : 'bg-amber-50 text-amber-800'
                            }`}
                          >
                            {docRes.verified ? 'Verified' : 'Needs Review'}
                          </span>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}

          {Array.isArray(runResult.risk_summary?.recommended_actions) &&
            runResult.risk_summary.recommended_actions.length > 0 && (
              <div className="rounded-lg border border-emerald-200 bg-emerald-50/50 p-3 text-xs space-y-1">
                <p className="font-bold text-[#0F2442]">Recommended Actions</p>
                <ul className="list-disc pl-4 space-y-0.5 text-[#334155]">
                  {runResult.risk_summary.recommended_actions.map((a, idx) => (
                    <li key={idx}>{a}</li>
                  ))}
                </ul>
              </div>
            )}

          {runResult.interrupted_for_human_review && (
            <div className="flex flex-wrap items-center gap-2 border-t border-[#E5E7EB] pt-3">
              <span className="text-xs font-medium text-amber-800">Human review required:</span>
              <button
                type="button"
                disabled={resuming}
                onClick={() => handleResume('approve')}
                className="rounded-lg bg-[#059669] px-3 py-1.5 text-[11px] font-semibold text-white hover:bg-[#047857] disabled:opacity-50"
              >
                Approve
              </button>
              <button
                type="button"
                disabled={resuming}
                onClick={() => handleResume('request_more_documents')}
                className="rounded-lg border border-amber-300 bg-amber-50 px-3 py-1.5 text-[11px] font-semibold text-amber-800 hover:bg-amber-100 disabled:opacity-50"
              >
                Request More Docs
              </button>
              <button
                type="button"
                disabled={resuming}
                onClick={() => handleResume('request_manual_verification')}
                className="rounded-lg border border-[#E5E7EB] bg-white px-3 py-1.5 text-[11px] font-semibold text-[#0F2442] hover:bg-[#F8FAFC] disabled:opacity-50"
              >
                Manual Review
              </button>
            </div>
          )}
        </div>
      )}

      <div className="space-y-3">
        {groups.map((group) => (
          <div key={group.key} className="rounded-xl border border-[#E5E7EB] bg-[#FBF9FC] p-4 space-y-2">
            <h3 className="flex items-center gap-1.5 text-xs font-bold uppercase tracking-wide text-[#0F2442]">
              <FileCheck2 className="h-3.5 w-3.5 text-[#059669]" />
              {group.title}
            </h3>
            <div className="divide-y divide-[#E5E7EB] rounded-lg border border-[#E5E7EB] bg-white">
              {group.docs.map((doc) => {
                const match = findMatchingDoc(doc);
                const isUploading = uploadingKey === doc.key;
                const badge = match ? uploadedStatus : notUploadedStatus;
                return (
                  <div
                    key={doc.key}
                    className="flex flex-wrap items-center justify-between gap-3 px-3.5 py-2.5 text-xs"
                  >
                    <div className="min-w-0">
                      <span className="font-medium text-[#0F172A]">
                        {doc.label}
                        {doc.required !== false && <span className="ml-0.5 text-[#DC2626]">*</span>}
                      </span>
                      {match?.filename && (
                        <p className="truncate text-[11px] text-[#64748B]">
                          <CheckCircle2 className="mr-1 inline h-3 w-3 text-[#059669]" />
                          {match.filename}
                        </p>
                      )}
                    </div>

                    <div className="flex shrink-0 items-center gap-2">
                      <span className={`rounded-md border px-2 py-0.5 text-[10px] font-semibold ${badge.className}`}>
                        {badge.label}
                      </span>
                      {match && (
                        <button
                          type="button"
                          onClick={() => handleDownload(match)}
                          className="inline-flex items-center gap-1 rounded-md border border-[#E5E7EB] px-2 py-1 text-[11px] font-medium text-[#0F2442] hover:bg-[#F8FAFC]"
                        >
                          <Download className="h-3 w-3" />
                        </button>
                      )}
                      <input
                        ref={(el) => {
                          fileInputsRef.current[doc.key] = el;
                        }}
                        type="file"
                        accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff"
                        className="hidden"
                        onChange={(e) => handleUpload(doc, e.target.files?.[0])}
                      />
                      <button
                        type="button"
                        disabled={isUploading}
                        onClick={() => fileInputsRef.current[doc.key]?.click()}
                        className="inline-flex items-center gap-1 rounded-md border border-[#0F2442]/20 bg-white px-2.5 py-1 text-[11px] font-semibold text-[#0F2442] hover:bg-[#F1F5F9] disabled:opacity-50"
                      >
                        {isUploading ? (
                          <Loader2 className="h-3 w-3 animate-spin" />
                        ) : (
                          <Upload className="h-3 w-3" />
                        )}
                        {match ? 'Replace' : 'Upload'}
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
