import { Handshake } from 'lucide-react';
import { PageHeader } from '../../components/common/PageHeader';

const STAGES = [
  { key: 'enquiry', label: 'New Enquiry', count: 0 },
  { key: 'viewing', label: 'Viewing Done', count: 0 },
  { key: 'offer', label: 'Offer Submitted', count: 0 },
  { key: 'negotiation', label: 'Owner Review', count: 0 },
  { key: 'closed', label: 'Closed Deal', count: 0 },
];

export function BrokerDealsPage() {
  return (
    <div className="space-y-5">
      <PageHeader
        title="Deal Pipeline"
        subtitle="Track sale and rental deals from enquiry through viewing, offer, owner decision, and handover."
      />

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
        {STAGES.map((stage) => (
          <div
            key={stage.key}
            className="flex flex-col rounded-2xl border border-[#E5E7EB] bg-white p-3.5 shadow-xs min-h-[180px]"
          >
            <div className="flex items-center justify-between border-b border-[#E5E7EB] pb-2.5">
              <span className="text-xs font-bold text-[#0F2442]">{stage.label}</span>
              <span className="rounded-md bg-[#F5F3F6] px-1.5 py-0.5 text-[11px] font-bold text-[#64748B] tabular-nums">
                {stage.count}
              </span>
            </div>
            <div className="flex flex-1 flex-col items-center justify-center py-6 text-center text-[11px] text-[#94A3B8]">
              <Handshake className="mb-1.5 h-5 w-5 opacity-50" />
              No deals yet
            </div>
          </div>
        ))}
      </div>

      <p className="text-center text-xs text-[#64748B]">
        Once a rental deal closes, hand over occupancy to the <strong>Property Manager</strong> (`tenant_occupancies`).
      </p>
    </div>
  );
}
