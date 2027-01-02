// Unified 5-Role Architecture (NO Super Admin).
export const OWNER_ALLOWED_ROLES = ['property_owner'];

export const ALL_SYSTEM_ROLES = {
  property_owner: {
    key: 'property_owner',
    label: 'Property Owner',
    portal: 'Property Owner Workspace',
    route: '/owner/dashboard',
    allowed: true,
  },
  property_manager: {
    key: 'property_manager',
    label: 'Property Manager',
    portal: 'Property Manager Operations',
    route: '/manager/dashboard',
    allowed: false,
  },
  broker: {
    key: 'broker',
    label: 'Broker',
    portal: 'Broker Listings & Deals',
    route: '/broker/dashboard',
    allowed: false,
  },
  user: {
    key: 'user',
    label: 'User (Buyer / Tenant)',
    portal: 'Buyer & Tenant App',
    route: '/user/dashboard',
    allowed: false,
  },
  technician: {
    key: 'technician',
    label: 'Technician',
    portal: 'Technician Job App',
    route: '/technician/dashboard',
    allowed: false,
  },
};

export const LEGAL_VERIFICATION_STATUSES = {
  not_uploaded: { key: 'not_uploaded', label: 'Not Uploaded', className: 'bg-slate-100 text-slate-600 border-slate-200' },
  uploaded: { key: 'uploaded', label: 'Uploaded', className: 'bg-blue-50 text-blue-700 border-blue-200' },
  processing: { key: 'processing', label: 'Processing', className: 'bg-indigo-50 text-indigo-700 border-indigo-200' },
  verified_ai_passed: { key: 'verified_ai_passed', label: 'Verified — AI checks passed', className: 'bg-emerald-50 text-[#006C4A] border-emerald-200' },
  needs_attention: { key: 'needs_attention', label: 'Needs Attention', className: 'bg-amber-50 text-amber-800 border-amber-200' },
  manual_legal_review_required: { key: 'manual_legal_review_required', label: 'Manual Legal Review Required', className: 'bg-orange-50 text-orange-800 border-orange-200' },
  rejected: { key: 'rejected', label: 'Rejected', className: 'bg-red-50 text-[#DC2626] border-red-200' },
};

export const LEGAL_DOCUMENT_GROUPS = [
  {
    key: 'owner_identity',
    title: 'Owner Identity',
    docs: [
      { key: 'emirates_id', label: 'Emirates ID', required: true },
      { key: 'passport', label: 'Passport Copy', required: true },
      { key: 'address_proof', label: 'Proof of Residence / DEWA Bill', required: false },
    ],
  },
  {
    key: 'property_ownership',
    title: 'Property Ownership (DLD)',
    docs: [
      { key: 'title_deed', label: 'Title Deed', required: true },
      { key: 'oqood', label: 'Oqood (Off-Plan)', required: false },
      { key: 'spa', label: 'Sale & Purchase Agreement (SPA)', required: false },
      { key: 'floor_plan', label: 'DLD Floor Plan / Affection Plan', required: false },
      { key: 'service_charge_noc', label: 'Developer / Service Charge NOC', required: false },
    ],
  },
  {
    key: 'building',
    title: 'Building & Compliance',
    docs: [
      { key: 'dm_building_approval', label: 'Dubai Municipality Building Approval', required: false },
      { key: 'building_completion_cert', label: 'Building Completion Certificate (BCC)', required: false },
      { key: 'ejari_certificate', label: 'Existing Ejari Certificate', required: false },
    ],
  },
  {
    key: 'commercial_institutional',
    title: 'Commercial / Institutional',
    categories: ['Commercial', 'Institutional'],
    docs: [
      { key: 'trade_license', label: 'DET Trade License', required: true },
      { key: 'fire_safety_certificate', label: 'Civil Defense Fire Safety Certificate', required: true },
      { key: 'land_use_approval', label: 'DM Land-Use / Zoning Approval', required: true },
      { key: 'institutional_approval', label: 'KHDA / DHA Approval', required: false },
    ],
  },
  {
    key: 'special_cases',
    title: 'Special Ownership Cases',
    docs: [
      { key: 'joint_ownership_docs', label: 'Co-Owner Emirates ID & Passport', ownershipTypes: ['joint'] },
      { key: 'inheritance_docs', label: 'Dubai Courts Succession Certificate', ownershipTypes: ['inherited'] },
      { key: 'power_of_attorney', label: 'Notary-Attested Power of Attorney (POA)', ownershipTypes: ['poa'] },
      { key: 'company_ownership_docs', label: 'Company Trade License & MOA', ownershipTypes: ['company'] },
      { key: 'mortgage_release_noc', label: 'Mortgage Liability Letter / Clearance NOC', requiresMortgage: true },
    ],
  },
];

export function getRequiredLegalChecklist({
  category = 'Residential',
  ownershipType = 'sole',
  hasMortgage = false,
} = {}) {
  return LEGAL_DOCUMENT_GROUPS.map((group) => {
    if (group.categories && !group.categories.includes(category)) {
      return null;
    }
    const docs = group.docs.filter((d) => {
      if (d.ownershipTypes && !d.ownershipTypes.includes(ownershipType)) return false;
      if (d.requiresMortgage && !hasMortgage) return false;
      return true;
    });
    if (!docs.length) return null;
    return { ...group, docs };
  }).filter(Boolean);
}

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
    color: '#059669',
    bgClass: 'bg-[#F0FDF4]',
    textClass: 'text-[#006C4A]',
    borderClass: 'border-[#BBF7D0]',
    dotClass: 'bg-[#059669]',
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
  'Institutional Building',
];

export const RISK_LEVELS = {
  high: { key: 'high', label: 'High Risk', tone: 'danger' },
  medium: { key: 'medium', label: 'Medium Risk', tone: 'warning' },
  low: { key: 'low', label: 'Low Risk', tone: 'success' },
};

export const OWNER_NAV_ITEMS = [
  { key: 'dashboard', label: 'Dashboard', path: '/owner/dashboard', icon: 'LayoutDashboard' },
  { key: 'properties', label: 'My Properties', path: '/owner/properties', icon: 'Building2' },
  { key: 'add-property', label: 'Add Property', path: '/owner/properties/new', icon: 'PlusCircle' },
  { key: 'listings', label: 'Property Listings', path: '/owner/listings', icon: 'Tag' },
  { key: 'enquiries', label: 'Enquiries & Offers', path: '/owner/enquiries', icon: 'Handshake' },
  { key: 'deals', label: 'Deals & Transactions', path: '/owner/deals', icon: 'CheckSquare' },
  { key: 'brokers', label: 'Broker Management', path: '/owner/brokers', icon: 'Briefcase' },
  { key: 'managers', label: 'Manager Management', path: '/owner/managers', icon: 'UserCog' },
  { key: 'complaints', label: 'Maintenance Overview', path: '/owner/complaints', icon: 'MessageSquareWarning' },
  { key: 'approvals', label: 'Approvals', path: '/owner/approvals', icon: 'CheckSquare' },
  { key: 'passport', label: 'Property Passport', path: '/owner/property-passport', icon: 'FileBadge2' },
  { key: 'insights', label: 'AI Insights', path: '/owner/ai-insights', icon: 'Sparkles' },
  { key: 'repairs', label: 'Repairs & Status', path: '/owner/repairs', icon: 'Wrench' },
  { key: 'reports', label: 'Reports & Analytics', path: '/owner/reports', icon: 'BarChart3' },
  { key: 'notifications', label: 'Notifications', path: '/owner/notifications', icon: 'Bell' },
  { key: 'settings', label: 'Settings', path: '/owner/settings', icon: 'Settings' },
];
