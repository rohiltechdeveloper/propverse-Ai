import { TIER_CONFIG } from '../../constants/domain';
import { cn } from '../../utils/formatters';

export function TierBadge({ tier, compact = false, className = '' }) {
  const cfg = TIER_CONFIG[tier] || TIER_CONFIG.tier_3;
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 text-xs font-medium whitespace-nowrap',
        cfg.bgClass,
        cfg.textClass,
        cfg.borderClass,
        className
      )}
    >
      <span className={cn('h-1.5 w-1.5 rounded-full shrink-0', cfg.dotClass)} aria-hidden="true" />
      <span>{compact ? `${cfg.shortLabel} · ${cfg.levelName}` : cfg.label}</span>
    </span>
  );
}
