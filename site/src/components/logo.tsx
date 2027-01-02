import { cn } from '@/lib/cn';

export function Logo({ size = 30, className }: { size?: number; className?: string }) {
  return (
    <span className={cn('kirx-logo', className)} style={{ height: size, aspectRatio: '2960 / 840' }}>
      <span className="sr-only">kirX</span>
    </span>
  );
}
