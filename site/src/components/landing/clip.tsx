import { useEffect, useId, useRef, useState } from 'react';

type Entry = {
  id: string;
  el: HTMLElement;
  visible: boolean;
  setActive: (on: boolean) => void;
};

const entries = new Map<string, Entry>();
let forcedId: string | null = null;
let reduced = false;

function schedule() {
  if (typeof window === 'undefined') return;
  if (document.hidden) {
    for (const e of entries.values()) e.setActive(false);
    return;
  }
  let winner: Entry | null = null;
  if (forcedId && entries.has(forcedId)) {
    const f = entries.get(forcedId)!;
    if (f.visible) winner = f;
    else forcedId = null;
  }
  if (!winner && !reduced) {
    const mid = window.innerHeight / 2;
    let bestDist = Infinity;
    for (const e of entries.values()) {
      if (!e.visible) continue;
      const r = e.el.getBoundingClientRect();
      const dist = Math.abs(r.top + r.height / 2 - mid);
      if (dist < bestDist) {
        bestDist = dist;
        winner = e;
      }
    }
  }
  for (const e of entries.values()) e.setActive(e === winner);
}

let wired = false;
function wireGlobal() {
  if (wired || typeof window === 'undefined') return;
  wired = true;
  const mq = window.matchMedia('(prefers-reduced-motion: reduce)');
  reduced = mq.matches;
  mq.addEventListener('change', () => {
    reduced = mq.matches;
    if (reduced) forcedId = null;
    schedule();
  });
  document.addEventListener('visibilitychange', schedule);
  window.addEventListener('scroll', schedule, { passive: true });
}

export type ClipProps = {
  slug: string;
  label: string;
  sentence: string;
  note?: string;
};

export function Clip({ slug, label, sentence, note }: ClipProps) {
  const id = useId();
  const boxRef = useRef<HTMLDivElement>(null);
  const videoRef = useRef<HTMLVideoElement>(null);
  const [near, setNear] = useState(false);
  const [active, setActive] = useState(false);
  const [manualPause, setManualPause] = useState(false);

  useEffect(() => {
    wireGlobal();
    const el = boxRef.current;
    if (!el) return;
    const entry: Entry = { id, el, visible: false, setActive };
    entries.set(id, entry);

    const nearObs = new IntersectionObserver(
      ([e]) => {
        if (e.isIntersecting) {
          setNear(true);
          nearObs.disconnect();
        }
      },
      { rootMargin: '240px 0px' },
    );
    nearObs.observe(el);

    const visObs = new IntersectionObserver(
      ([e]) => {
        entry.visible = e.intersectionRatio >= 0.45;
        if (!entry.visible && forcedId === id) forcedId = null;
        schedule();
      },
      { threshold: [0, 0.45] },
    );
    visObs.observe(el);

    return () => {
      nearObs.disconnect();
      visObs.disconnect();
      entries.delete(id);
      if (forcedId === id) forcedId = null;
      schedule();
    };
  }, [id]);

  const shouldPlay = near && active && !manualPause;

  useEffect(() => {
    const v = videoRef.current;
    if (!v) return;
    if (shouldPlay) {
      v.play().catch(() => {});
    } else {
      v.pause();
    }
  }, [shouldPlay]);

  const toggle = () => {
    setNear(true);
    if (shouldPlay) {
      setManualPause(true);
      if (forcedId === id) forcedId = null;
    } else {
      setManualPause(false);
      forcedId = id;
      schedule();
    }
  };

  return (
    <article className="clip-row">
      <div className="clip-copy">
        <p className="clip-sentence">{sentence}</p>
        {note && <small className="clip-note">{note}</small>}
      </div>
      <div className="clip-frame" ref={boxRef}>
        <video
          ref={videoRef}
          width={960}
          height={540}
          muted
          loop
          playsInline
          preload="none"
          poster={`/assets/clips/${slug}.webp`}
          aria-label={label}
        >
          {near && (
            <>
              <source src={`/assets/clips/${slug}.webm`} type="video/webm" />
              <source src={`/assets/clips/${slug}.mp4`} type="video/mp4" />
            </>
          )}
        </video>
        <button
          type="button"
          className="clip-toggle"
          onClick={toggle}
          aria-pressed={shouldPlay}
          aria-label={shouldPlay ? `Pause ${label}` : `Play ${label}`}
        >
          {shouldPlay ? 'Pause' : 'Play'}
        </button>
      </div>
    </article>
  );
}
