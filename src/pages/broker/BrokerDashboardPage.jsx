import { Compass, Handshake, Info, MessageSquare, Tag, Users } from 'lucide-react';
import { Link } from 'react-router-dom';
import { PageHeader } from '../../components/common/PageHeader';
import { StatCard } from '../../components/common/StatCard';

export function BrokerDashboardPage() {
  return (
    <div className="space-y-6">
      <PageHeader
        title="Broker Dashboard"
        subtitle="Manage assigned sale & rental listings, buyer/tenant clients, enquiries, and active deals."
        actions={
          <Link
            to="/broker/discover"
            className="inline-flex items-center gap-1.5 rounded-xl bg-[#0F2442] px-4 py-2 text-xs font-semibold text-white hover:bg-[#000E26]"
          >
            <Compass className="h-4 w-4 text-[#34D399]" /> Discover Properties
          </Link>
        }
      />

      <div className="flex items-start gap-2.5 rounded-xl border border-blue-200 bg-blue-50/70 p-3.5 text-xs text-blue-900">
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-[#0F2442]" />
        <span>
          <strong>Backend Pending (`006_marketplace_mysql.sql`):</strong> Live broker metrics will populate automatically once `/api/v1/broker-assignments`, `/api/v1/listings`, `/api/v1/enquiries`, and `/api/v1/offers` are deployed.
        </span>
      </div>

      <section className="grid grid-cols-2 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard title="Assigned Listings" value="0" subtitle="Sale & rental mandates" icon={Tag} accent="blue" />
        <StatCard title="Active Clients" value="0" subtitle="Buyers & tenants" icon={Users} accent="green" />
        <StatCard title="Open Enquiries" value="0" subtitle="Awaiting response" icon={MessageSquare} accent="amber" />
        <StatCard title="Deals in Pipeline" value="0" subtitle="Offers & negotiations" icon={Handshake} accent="green" />
      </section>

      <section className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {[
          { to: '/broker/discover', title: 'Discover Properties', desc: 'Browse owner properties open for sale & leasing mandates.', icon: Compass },
          { to: '/broker/listings', title: 'My Assigned Listings', desc: 'View listings assigned to you by property owners.', icon: Tag },
          { to: '/broker/clients', title: 'My Clients', desc: 'Track prospective buyers and tenants you represent.', icon: Users },
          { to: '/broker/enquiries', title: 'Enquiries & Viewings', desc: 'Schedule visits and follow up on incoming leads.', icon: MessageSquare },
          { to: '/broker/deals', title: 'Deal Pipeline', desc: 'Move offers from viewing through owner approval to close.', icon: Handshake },
        ].map((card) => {
          const Icon = card.icon;
          return (
            <Link
              key={card.to}
              to={card.to}
              className="rounded-2xl border border-[#E5E7EB] bg-white p-5 shadow-xs transition-colors hover:border-[#059669]"
            >
              <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-[#F5F3F6] text-[#0F2442]">
                <Icon className="h-5 w-5" />
              </div>
              <h2 className="mt-3 text-sm font-semibold text-[#0F172A]">{card.title}</h2>
              <p className="mt-1 text-xs text-[#64748B]">{card.desc}</p>
            </Link>
          );
        })}
      </section>
    </div>
  );
}
