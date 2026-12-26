// Property Owner Web Application strictly permits ONLY the 'property_owner' role.
// 'property_manager', 'tenant', 'technician', and optional 'super_admin' are separate roles.
export const OWNER_ALLOWED_ROLES = ['property_owner'];

export const ALL_SYSTEM_ROLES = {
  property_owner: {
    key: 'property_owner',
    label: 'Property Owner',
    portal: 'Property Owner Web Portal',
    allowed: true,
  },
  property_manager: {
    key: 'property_manager',
    label: 'Property Manager',
    portal: 'Property Manager Operations Panel',
    allowed: false,
  },
  tenant: {
    key: 'tenant',
    label: 'Tenant',
    portal: 'Tenant Mobile App',
    allowed: false,
  },
  technician: {
    key: 'technician',
    label: 'Technician',
    portal: 'Technician Mobile App',
    allowed: false,
  },
  super_admin: {
    key: 'super_admin',
    label: 'Super Admin',
    portal: 'Super Admin Platform Panel',
    allowed: false,
  },
};

export const MANAGER_ASSIGNMENT_STATUSES = {
  active: { key: 'active', label: 'Active', tone: 'success' },
  invited: { key: 'invited', label: 'Invited / Pending', tone: 'warning' },
  ended: { key: 'ended', label: 'Ended (Reassigned)', tone: 'neutral' },
  removed: { key: 'removed', label: 'Removed', tone: 'danger' },
};

export const TIER_CONFIG = {
  tier_1: {
    key: 'tier_1',
    shortLabel: 'Tier 1',
    label: 'Tier 1 — Critical',
    levelName: 'Critical',
    color: '#DC2626',
    bgClass: 'bg-[#FEF2F2]',
    textClass: 'text-[#DC2626]',
    borderClass: 'border-[#FECACA]',
    dotClass: 'bg-[#DC2626]',
  },
  tier_2: {
    key: 'tier_2',
    shortLabel: 'Tier 2',
    label: 'Tier 2 — Urgent',
    levelName: 'Urgent',
    color: '#F59E0B',
    bgClass: 'bg-[#FFFBEB]',
    textClass: 'text-[#B45309]',
    borderClass: 'border-[#FDE68A]',
    dotClass: 'bg-[#F59E0B]',
  },
  tier_3: {
    key: 'tier_3',
    shortLabel: 'Tier 3',
    label: 'Tier 3 — Routine',
    levelName: 'Routine',
    color: '#16A34A',
    bgClass: 'bg-[#F0FDF4]',
    textClass: 'text-[#15803D]',
    borderClass: 'border-[#BBF7D0]',
    dotClass: 'bg-[#16A34A]',
  },
};

export const COMPLAINT_STATUSES = {
  submitted: { key: 'submitted', label: 'Submitted', tone: 'neutral' },
  ai_analyzed: { key: 'ai_analyzed', label: 'AI Analyzed', tone: 'info' },
  awaiting_approval: { key: 'awaiting_approval', label: 'Awaiting Approval', tone: 'warning' },
  approved: { key: 'approved', label: 'Approved', tone: 'primary' },
  technician_assigned: { key: 'technician_assigned', label: 'Technician Assigned', tone: 'primary' },
  in_progress: { key: 'in_progress', label: 'In Progress', tone: 'info' },
  completed: { key: 'completed', label: 'Completed', tone: 'success' },
  verified: { key: 'verified', label: 'Verified', tone: 'success' },
  rejected: { key: 'rejected', label: 'Rejected', tone: 'danger' },
};

export const REPAIR_STATUSES = {
  awaiting_assignment: { key: 'awaiting_assignment', label: 'Awaiting Assignment', tone: 'neutral', step: 1 },
  assigned: { key: 'assigned', label: 'Assigned', tone: 'primary', step: 2 },
  accepted: { key: 'accepted', label: 'Accepted', tone: 'primary', step: 3 },
  in_progress: { key: 'in_progress', label: 'In Progress', tone: 'info', step: 4 },
  waiting_for_approval: { key: 'waiting_for_approval', label: 'Waiting for Approval', tone: 'warning', step: 5 },
  completed: { key: 'completed', label: 'Completed', tone: 'success', step: 6 },
  awaiting_verification: { key: 'awaiting_verification', label: 'Awaiting Verification', tone: 'warning', step: 7 },
  verified: { key: 'verified', label: 'Verified', tone: 'success', step: 8 },
};

export const REPAIR_TIMELINE_STAGES = [
  'awaiting_assignment',
  'assigned',
  'accepted',
  'in_progress',
  'waiting_for_approval',
  'completed',
  'awaiting_verification',
  'verified',
];

export const APPROVAL_STATUSES = {
  pending: { key: 'pending', label: 'Pending', tone: 'warning' },
  more_info_requested: { key: 'more_info_requested', label: 'More Info Requested', tone: 'info' },
  approved: { key: 'approved', label: 'Approved', tone: 'success' },
  rejected: { key: 'rejected', label: 'Rejected', tone: 'danger' },
};

export const APPROVAL_TYPES = {
  repair_approval: 'Major Repair Approval',
  expense_approval: 'Additional Repair Expense',
  technician_quotation: 'High-Value Maintenance Approval',
  additional_repair_cost: 'Additional Repair Cost',
  emergency_repair_review: 'Emergency Safety Post-Review',
};

export const COMPLAINT_CATEGORIES = [
  'HVAC & Cooling',
  'Plumbing',
  'Electrical',
  'Fire & Safety',
  'Elevators',
  'Structural & Civil',
  'Smart Home & Security',
];

export const PROPERTY_TYPES = [
  'Residential Tower',
  'Luxury Villa',
  'Commercial Suites',
  'Townhouse Community',
];

export const RISK_LEVELS = {
  high: { key: 'high', label: 'High Risk', tone: 'danger' },
  medium: { key: 'medium', label: 'Medium Risk', tone: 'warning' },
  low: { key: 'low', label: 'Low Risk', tone: 'success' },
};

export const OWNER_NAV_ITEMS = [
  { key: 'dashboard', label: 'Owner Dashboard', path: '/owner/dashboard', icon: 'LayoutDashboard' },
  { key: 'properties', label: 'My Properties', path: '/owner/properties', icon: 'Building2' },
  { key: 'managers', label: 'Property Managers', path: '/owner/managers', icon: 'UserCog' },
  { key: 'complaints', label: 'Maintenance & Complaints', path: '/owner/complaints', icon: 'MessageSquareWarning' },
  { key: 'insights', label: 'AI Insights', path: '/owner/ai-insights', icon: 'Sparkles' },
  { key: 'repairs', label: 'Repairs & Status', path: '/owner/repairs', icon: 'Wrench' },
  { key: 'approvals', label: 'Approvals', path: '/owner/approvals', icon: 'CheckSquare' },
  { key: 'passport', label: 'Property Passport', path: '/owner/property-passport', icon: 'FileBadge2' },
  { key: 'reports', label: 'Reports & Analytics', path: '/owner/reports', icon: 'BarChart3' },
  { key: 'notifications', label: 'Notifications', path: '/owner/notifications', icon: 'Bell' },
  { key: 'settings', label: 'Settings & Profile', path: '/owner/settings', icon: 'Settings' },
];
