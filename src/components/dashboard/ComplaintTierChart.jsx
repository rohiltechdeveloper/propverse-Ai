import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip } from 'recharts';
import { ChartCard } from '../common/ChartCard';

export function ComplaintTierChart({ data = [] }) {
  const total = data.reduce((sum, item) => sum + (item.count || 0), 0);

  return (
    <ChartCard
      title="Complaint Overview by AI Tier"
      subtitle="Distribution across Critical, Urgent, and Routine classifications"
    >
      <div className="grid grid-cols-1 items-center gap-4 sm:grid-cols-5">
        <div className="h-52 sm:col-span-3">
          <ResponsiveContainer width="100%" height="100%">
            <PieChart>
              <Pie
                data={data}
                dataKey="count"
                nameKey="name"
                innerRadius={52}
                outerRadius={78}
                paddingAngle={3}
                strokeWidth={0}
              >
                {data.map((entry) => (
                  <Cell key={entry.tier} fill={entry.color} />
                ))}
              </Pie>
              <Tooltip
                formatter={(value, name) => [`${value} complaints`, name]}
                contentStyle={{
                  borderRadius: '8px',
                  border: '1px solid #E2E8F0',
                  fontSize: '12px',
                }}
              />
            </PieChart>
          </ResponsiveContainer>
        </div>

        <div className="space-y-3 sm:col-span-2">
          <div className="rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] px-3 py-2">
            <p className="text-[11px] font-medium uppercase tracking-wide text-[#64748B]">
              Total Tracked
            </p>
            <p className="text-xl font-semibold text-[#0F172A] tabular-nums">{total}</p>
          </div>

          <div className="space-y-2">
            {data.map((item) => {
              const pct = total ? Math.round((item.count / total) * 100) : 0;
              return (
                <div
                  key={item.tier}
                  className="flex items-center justify-between gap-2 text-xs"
                >
                  <div className="flex items-center gap-2 min-w-0">
                    <span
                      className="h-2.5 w-2.5 shrink-0 rounded-full"
                      style={{ backgroundColor: item.color }}
                      aria-hidden="true"
                    />
                    <span className="truncate font-medium text-[#0F172A]">
                      {item.name}
                    </span>
                  </div>
                  <span className="shrink-0 font-semibold text-[#0F172A] tabular-nums">
                    {item.count}{' '}
                    <span className="font-normal text-[#64748B]">({pct}%)</span>
                  </span>
                </div>
              );
            })}
          </div>
        </div>
      </div>
    </ChartCard>
  );
}
