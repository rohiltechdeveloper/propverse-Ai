import { CheckCircle2, Circle, Clock } from 'lucide-react';
import { REPAIR_STATUSES, REPAIR_TIMELINE_STAGES } from '../../../constants/domain';
import { cn, formatDateTime } from '../../../utils/formatters';

export function RepairTimeline({ currentStatus, events = [] }) {
  const currentStep = REPAIR_STATUSES[currentStatus]?.step || 1;
  const eventByStage = new Map();
  events.forEach((ev) => {
    eventByStage.set(ev.stage, ev);
  });

  return (
    <div className="space-y-3">
      {REPAIR_TIMELINE_STAGES.map((stageKey, index) => {
        const meta = REPAIR_STATUSES[stageKey];
        const event = eventByStage.get(stageKey);
        const isDone = Boolean(event) || (meta?.step || 0) < currentStep;
        const isCurrent = stageKey === currentStatus;

        return (
          <div key={stageKey} className="relative flex gap-3">
            {index < REPAIR_TIMELINE_STAGES.length - 1 && (
              <span
                aria-hidden="true"
                className={cn(
                  'absolute left-[11px] top-6 h-[calc(100%-6px)] w-0.5',
                  isDone ? 'bg-[#2563EB]/40' : 'bg-[#E2E8F0]'
                )}
              />
            )}
            <div className="relative z-10 mt-0.5 shrink-0">
              {isDone && !isCurrent ? (
                <CheckCircle2 className="h-6 w-6 rounded-full bg-white text-[#16A34A]" />
              ) : isCurrent ? (
                <Clock className="h-6 w-6 rounded-full bg-blue-50 p-0.5 text-[#2563EB]" />
              ) : (
                <Circle className="h-6 w-6 rounded-full bg-white text-[#CBD5E1]" />
              )}
            </div>
            <div className="min-w-0 flex-1 pb-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p
                  className={cn(
                    'text-xs font-semibold',
                    isCurrent
                      ? 'text-[#2563EB]'
                      : isDone
                        ? 'text-[#0F172A]'
                        : 'text-[#94A3B8]'
                  )}
                >
                  {meta?.label || stageKey}
                </p>
                {event?.timestamp && (
                  <span className="text-[11px] text-[#64748B]">
                    {formatDateTime(event.timestamp)}
                  </span>
                )}
              </div>
              {event && (
                <p className="mt-0.5 text-xs text-[#64748B]">
                  {event.label} · <span className="font-medium text-[#0F172A]">{event.actor}</span>
                </p>
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
}
