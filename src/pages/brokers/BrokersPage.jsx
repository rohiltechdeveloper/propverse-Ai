import { Briefcase } from 'lucide-react';
import { EmptyState } from '../../components/common/EmptyState';
import { PageHeader } from '../../components/common/PageHeader';

export function BrokersPage() {
  return (
    <div className="space-y-5">
      <PageHeader
        title="Broker Management"
        subtitle="Invite, assign, and track brokers marketing your sale and rental listings — preserving full assignment history."
      />

      <EmptyState
        icon={Briefcase}
        title="Broker Management API Pending"
        description="Once backend migration 006_marketplace_mysql.sql (brokers table + /api/v1/owner/brokers & /broker-assignments) is deployed, you can invite and assign brokers to properties directly from this page."
      />
    </div>
  );
}
