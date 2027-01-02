// Property Manager Web Application strictly permits ONLY the 'property_manager' role.
// 'property_owner', 'tenant', 'technician', and 'super_admin' are separate roles.
export const MANAGER_ALLOWED_ROLES = ['property_manager'];

// Legacy backend alias normalization helper (see BACKEND_API_SPEC_FOR_TEAM.md)
export const LEGACY_ROLE_MAP = {
  manager: 'property_manager',
  owner: 'property_owner',
  service_provider: 'technician',
  tenant: 'tenant',
  super_admin: 'super_admin',
};

export function normalizeRole(role) {
  return LEGACY_ROLE_MAP[role] || role;
}

export const ALL_SYSTEM_ROLES = {
  property_manager: {
    key: 'property_manager',
    label: 'Property Manager',
    portal: 'Property Manager Operations Portal',
    allowed: true,
  },
  property_owner: {
    key: 'property_owner',
    label: 'Property Owner',
    portal: 'Property Owner Web Portal',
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
  under_review: { key: 'under_review', label: 'Under Review', tone: 'warning' },
  awaiting_approval: { key: 'awaiting_approval', label: 'Awaiting Approval', tone: 'warning' },
  approved: { key: 'approved', label: 'Approved', tone: 'primary' },
  technician_assigned: { key: 'technician_assigned', label: 'Technician Assigned', tone: 'primary' },
  in_progress: { key: 'in_progress', label: 'In Progress', tone: 'info' },
  completed: { key: 'completed', label: 'Completed', tone: 'success' },
  verified: { key: 'verified', label: 'Verified', tone: 'success' },
  escalated: { key: 'escalated', label: 'Escalated', tone: 'danger' },
};

export const AI_ASSESSMENT_STATUSES = {
  completed: { key: 'completed', label: 'Analyzed', tone: 'success' },
  pending: { key: 'pending', label: 'Pending AI', tone: 'warning' },
  unavailable: { key: 'unavailable', label: 'Unavailable', tone: 'neutral' },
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
  pending: { key: 'pending', label: 'Pending Owner', tone: 'warning' },
  more_info_requested: { key: 'more_info_requested', label: 'More Info Requested', tone: 'info' },
  approved: { key: 'approved', label: 'Approved', tone: 'success' },
  rejected: { key: 'rejected', label: 'Rejected', tone: 'danger' },
};

export const APPROVAL_TYPES = {
  major_repair_approval: 'Major Repair Approval',
  threshold_exceeded: 'Cost Exceeds Owner Threshold',
  additional_repair_work: 'Additional Repair Work',
  asset_replacement: 'Important Asset Replacement',
  emergency_post_review: 'Emergency Safety Post-Review',
};

export const COMPLAINT_CATEGORIES = [
  'HVAC & Cooling',
  'Plumbing',
  'Electrical',
  'Elevators',
  'Fire & Safety',
  'Structural & Civil',
  'Smart Home & Security',
];

export const PROPERTY_TYPES = [
  'Residential Tower',
  'Apartment Complex',
  'Commercial Suites',
  'Villa Community',
];

export const TECHNICIAN_SPECIALTIES = [
  'HVAC Technician',
  'Electrician',
  'Plumber',
  'Elevator Specialist',
  'Fire & Life Safety',
  'General Maintenance',
];

export const RISK_LEVELS = {
  high: { key: 'high', label: 'High Risk', tone: 'danger' },
  medium: { key: 'medium', label: 'Medium Risk', tone: 'warning' },
  low: { key: 'low', label: 'Low Risk', tone: 'success' },
};

export const MANAGER_NAV_SECTIONS = [
  {
    heading: 'Overview',
    items: [
      { key: 'dashboard', label: 'Dashboard', path: '/manager/dashboard', icon: 'LayoutDashboard' },
    ],
  },
  {
    heading: 'Property Operations',
    items: [
      { key: 'properties', label: 'My Properties', path: '/manager/properties', icon: 'Building2' },
      { key: 'units', label: 'Units', path: '/manager/units', icon: 'DoorOpen' },
      { key: 'tenants', label: 'Tenants', path: '/manager/tenants', icon: 'Users' },
      { key: 'handovers', label: 'Rental Handovers', path: '/manager/handovers', icon: 'DoorOpen' },
    ],
  },
  {
    heading: 'Maintenance Operations',
    items: [
      { key: 'complaints', label: 'Complaints', path: '/manager/complaints', icon: 'MessageSquareWarning' },
      { key: 'ai-assessment', label: 'AI Assessment', path: '/manager/ai-assessment', icon: 'Bot' },
      { key: 'technicians', label: 'Technicians', path: '/manager/technicians', icon: 'HardHat' },
      { key: 'repairs', label: 'Repair Tracking', path: '/manager/repairs', icon: 'Wrench' },
      { key: 'approvals', label: 'Owner Approvals', path: '/manager/approvals', icon: 'CheckSquare' },
    ],
  },
  {
    heading: 'Property Intelligence',
    items: [
      { key: 'passport', label: 'Property Passport', path: '/manager/property-passport', icon: 'FileBadge2' },
      { key: 'ai-insights', label: 'AI Insights', path: '/manager/ai-insights', icon: 'Sparkles' },
      { key: 'reports', label: 'Reports & Analytics', path: '/manager/reports', icon: 'BarChart3' },
    ],
  },
  {
    heading: 'Account',
    items: [
      { key: 'notifications', label: 'Notifications', path: '/manager/notifications', icon: 'Bell' },
      { key: 'settings', label: 'Settings', path: '/manager/settings', icon: 'Settings' },
      { key: 'profile', label: 'My Profile', path: '/manager/profile', icon: 'UserCircle' },
    ],
  },
];
