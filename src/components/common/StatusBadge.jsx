import {
  APPROVAL_STATUSES,
  COMPLAINT_STATUSES,
  REPAIR_STATUSES,
  RISK_LEVELS,
} from '../../constants/domain';
import { cn } from '../../utils/formatters';

const TONE_CLASSES = {
  neutral: 'bg-slate-100 text-slate-700 border-slate-200',
  info: 'bg-blue-50 text-blue-700 border-blue-200',
  primary: 'bg-indigo-50 text-indigo-700 border-indigo-200',
  warning: 'bg-amber-50 text-amber-800 border-amber-200',
  success: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  danger: 'bg-red-50 text-red-700 border-red-200',
};

const ALL_STATUS_MAPS = {
  ...COMPLAINT_STATUSES,
  ...REPAIR_STATUSES,
  ...APPROVAL_STATUSES,
  ...RISK_LEVELS,
  Active: { label: 'Active', tone: 'success' },
  'Maintenance Watch': { label: 'Maintenance Watch', tone: 'warning' },
  'Full Occupancy': { label: 'Full Occupancy', tone: 'success' },
  'High Occupancy': { label: 'High Occupancy', tone: 'info' },
  'Partial Vacancy': { label: 'Partial Vacancy', tone: 'warning' },
  Good: { label: 'Good', tone: 'success' },
  Fair: { label: 'Fair', tone: 'info' },
  'Attention Required': { label: 'Attention Required', tone: 'warning' },
  'Critical Watch': { label: 'Critical Watch', tone: 'danger' },
  Verified: { label: 'Verified', tone: 'success' },
  'In Progress': { label: 'In Progress', tone: 'info' },
  'Awaiting Verification': { label: 'Awaiting Verification', tone: 'warning' },
  Expired: { label: 'Expired', tone: 'danger' },
  'AMC Covered': { label: 'AMC Covered', tone: 'info' },
};

export function StatusBadge({ status, labelOverride, className = '' }) {
  const meta = ALL_STATUS_MAPS[status] || {
    label: labelOverride || String(status || 'Unknown'),
    tone: 'neutral',
  };
  const label = labelOverride || meta.label;
  const toneClass = TONE_CLASSES[meta.tone] || TONE_CLASSES.neutral;

  return (
    <span
      className={cn(
        'inline-flex items-center rounded-md border px-2 py-0.5 text-xs font-medium whitespace-nowrap',
        toneClass,
        className
      )}
    >
      {label}
    </span>
  );
}
