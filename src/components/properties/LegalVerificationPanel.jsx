import { FileCheck2, ShieldAlert } from 'lucide-react';
import { getRequiredLegalChecklist, LEGAL_VERIFICATION_STATUSES } from '../../constants/domain';

export function LegalVerificationPanel({ property }) {
  const groups = getRequiredLegalChecklist({
    category: property?.propertyType?.toLowerCase().includes('commercial')
      ? 'Commercial'
      : property?.propertyType?.toLowerCase().includes('institutional')
        ? 'Institutional'
        : 'Residential',
    ownershipType: 'sole',
    hasMortgage: false,
  });

  const notUploaded = LEGAL_VERIFICATION_STATUSES.not_uploaded;

  return (
    <div className="space-y-4">
      <div className="flex items-start gap-2.5 rounded-xl border border-amber-200 bg-amber-50/70 p-3.5 text-xs text-amber-900">
        <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" />
        <div>
          <p className="font-semibold">Automated AI Screening Only</p>
          <p className="mt-0.5">
            AI legal verification checks owner names, addresses, survey numbers, and missing documents. Results are <strong>not guaranteed legal title verification</strong>; flagged cases route to Manual Legal Review.
          </p>
        </div>
      </div>

      <div className="space-y-3">
        {groups.map((group) => (
          <div key={group.key} className="rounded-xl border border-[#E5E7EB] bg-[#FBF9FC] p-4 space-y-2">
            <h3 className="flex items-center gap-1.5 text-xs font-bold uppercase tracking-wide text-[#0F2442]">
              <FileCheck2 className="h-3.5 w-3.5 text-[#059669]" />
              {group.title}
            </h3>
            <div className="divide-y divide-[#E5E7EB] rounded-lg border border-[#E5E7EB] bg-white">
              {group.docs.map((doc) => (
                <div
                  key={doc.key}
                  className="flex items-center justify-between gap-3 px-3.5 py-2.5 text-xs"
                >
                  <span className="font-medium text-[#0F172A]">
                    {doc.label}
                    {doc.required !== false && <span className="ml-0.5 text-[#DC2626]">*</span>}
                  </span>
                  <span className={`shrink-0 rounded-md border px-2 py-0.5 text-[10px] font-semibold ${notUploaded.className}`}>
                    {notUploaded.label}
                  </span>
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
