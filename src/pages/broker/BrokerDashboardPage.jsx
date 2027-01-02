import { useEffect, useState } from 'react';
import {
  Activity,
  Briefcase,
  Calendar,
  CheckCircle2,
  Compass,
  Handshake,
  MessageSquare,
  Tag,
  Users,
  XCircle,
} from 'lucide-react';
import { Link } from 'react-router-dom';
import { toast } from 'sonner';
import { PageHeader } from '../../components/common/PageHeader';
import { StatCard } from '../../components/common/StatCard';
import { brokerService } from '../../services/brokerService';

export function BrokerDashboardPage() {
  const [dash, setDash] = useState(null);
  const [assignments, setAssignments] = useState([]);
  const [followupSummary, setFollowupSummary] = useState(null);
  const [viewings, setViewings] = useState([]);
  const [loading, setLoading] = useState(true);

  const load = async () => {
    setLoading(true);
    try {
      const [d, a, f, v] = await Promise.all([
        brokerService.getDashboard().catch(() => null),
        brokerService.listAssignments().catch(() => []),
        brokerService.getFollowupSummary().catch(() => null),
        brokerService.listViewings().catch(() => []),
      ]);
      setDash(d);
      setAssignments(a);
      setFollowupSummary(f);
      setViewings(v);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    let active = true;
    Promise.all([
      brokerService.getDashboard().catch(() => null),
      brokerService.listAssignments().catch(() => []),
      brokerService.getFollowupSummary().catch(() => null),
      brokerService.listViewings().catch(() => []),
    ])
      .then(([d, a, f, v]) => {
        if (!active) return;
        setDash(d);
        setAssignments(a);
        setFollowupSummary(f);
        setViewings(v);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  const handleInvite = async (id, status) => {
    try {
      await brokerService.updateAssignmentStatus(id, status);
      toast.success(`Assignment ${status}.`);
      load();
    } catch (err) {
      toast.error(err?.message || 'Unable to update assignment.');
    }
  };

  const pendingInvites = assignments.filter((a) => String(a.status).toLowerCase() === 'invited');
  const activeAssignments = assignments.filter((a) => String(a.status).toLowerCase() === 'active');

  return (
    <div className="space-y-6">
      <PageHeader
        title="Broker Command Center"
        subtitle="Sales & leasing pipeline, owner invitations, viewings SLA, follow-ups, and AI automation."
      />

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-3 xl:grid-cols-6">
        <StatCard
          label="Assigned Properties"
          value={loading ? '—' : activeAssignments.length}
          icon={Briefcase}
        />
        <StatCard
          label="Active Listings"
          value={loading ? '—' : dash?.kpis?.assigned_listings ?? dash?.assigned_listings ?? 0}
          icon={Tag}
        />
        <StatCard
          label="Open Enquiries"
          value={loading ? '—' : dash?.kpis?.open_enquiries ?? dash?.open_enquiries ?? 0}
          icon={MessageSquare}
        />
        <StatCard label="Viewings" value={loading ? '—' : viewings.length} icon={Calendar} />
        <StatCard
          label="Due Follow-Ups"
          value={loading ? '—' : followupSummary?.pending ?? followupSummary?.overdue ?? 0}
          icon={Users}
        />
        <StatCard
          label="Active Deals"
          value={loading ? '—' : dash?.kpis?.active_deals ?? dash?.active_deals ?? 0}
          icon={Handshake}
        />
      </div>

      {pendingInvites.length > 0 && (
        <section className="rounded-2xl border border-amber-200 bg-amber-50/70 p-4 space-y-3">
          <h2 className="text-sm font-bold text-[#0F2442]">
            Pending Owner Invitations ({pendingInvites.length})
          </h2>
          {pendingInvites.map((inv) => (
            <div
              key={inv.id}
              className="flex flex-wrap items-center justify-between gap-2 rounded-xl bg-white p-3 border border-amber-100 text-xs"
            >
              <span>
                <span className="font-semibold text-[#0F172A]">
                  Property #{inv.property_id}
                  {(inv.property_name || inv.property_title) ? ` — ${inv.property_name || inv.property_title}` : ''}
                </span>
                {inv.owner_name ? <span className="text-[#64748B]"> · Owner: {inv.owner_name}</span> : null}
              </span>
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={() => handleInvite(inv.id, 'active')}
                  className="inline-flex items-center gap-1 rounded-lg bg-[#059669] px-3 py-1.5 font-semibold text-white hover:bg-[#047857]"
                >
                  <CheckCircle2 className="h-3.5 w-3.5" /> Accept
                </button>
                <button
                  type="button"
                  onClick={() => handleInvite(inv.id, 'declined')}
                  className="inline-flex items-center gap-1 rounded-lg border border-red-200 bg-red-50 px-3 py-1.5 font-semibold text-red-700"
                >
                  <XCircle className="h-3.5 w-3.5" /> Decline
                </button>
              </div>
            </div>
          ))}
        </section>
      )}

      <section className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {[
          { to: '/broker/discover', title: 'AI Property Discovery', desc: 'Match buyer briefs in plain English', icon: Compass },
          { to: '/broker/listings', title: 'Listings & Photos', desc: 'Create, optimize & upload 4–5 photos', icon: Tag },
          { to: '/broker/enquiries', title: 'Enquiries & Viewings', desc: 'Lead AI, schedule & .ics invites', icon: Calendar },
          { to: '/broker/automation', title: 'Automation & AI Runs', desc: 'Monitor events & retry failed runs', icon: Activity },
        ].map((card) => {
          const Icon = card.icon;
          return (
            <Link
              key={card.to}
              to={card.to}
              className="group rounded-2xl border border-[#E5E7EB] bg-white p-4 shadow-xs transition hover:border-[#059669]"
            >
              <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-emerald-50 text-[#059669] group-hover:bg-[#059669] group-hover:text-white transition">
                <Icon className="h-4 w-4" />
              </div>
              <p className="mt-3 text-sm font-bold text-[#0F172A]">{card.title}</p>
              <p className="mt-0.5 text-xs text-[#64748B]">{card.desc}</p>
            </Link>
          );
        })}
      </section>

      <section className="space-y-3">
        <h2 className="text-sm font-bold text-[#0F172A]">
          My Assigned Properties ({activeAssignments.length})
        </h2>
        {activeAssignments.length === 0 ? (
          <div className="rounded-2xl border border-[#E5E7EB] bg-white p-5 text-xs text-[#64748B]">
            No active property assignments yet. When a Property Owner invites you, the invitation will appear above.
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {activeAssignments.map((a) => (
              <div key={a.id} className="rounded-2xl border border-[#E5E7EB] bg-white p-4 space-y-1 text-xs">
                <p className="text-sm font-bold text-[#0F172A]">
                  {a.property_name || a.property_title || `Property #${a.property_id}`}
                </p>
                <p className="text-[#64748B]">
                  Property #{a.property_id} · Assignment #{a.id} · Status: {a.status}
                  {a.owner_name ? ` · Owner: ${a.owner_name}` : ''}
                </p>
                {a.commission_percent ? (
                  <p className="font-semibold text-[#059669]">Commission: {a.commission_percent}%</p>
                ) : null}
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
