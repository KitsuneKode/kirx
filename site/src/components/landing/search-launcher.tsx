import { IconSearch } from '@tabler/icons-react';
import * as React from 'react';
import { prefetchSearchIndex } from '@/lib/search-prefetch';

const Opener = React.lazy(() => import('./search-opener'));

/** The landing page search button. The search code arrives on the first click, then the dialog opens; Ctrl K works on every docs page. */
export function SearchLauncher({ tone = 'page' }: { tone?: 'page' | 'brand' }) {
  const [opened, setOpened] = React.useState(0);
  return (
    <>
      <button
        type="button"
        data-press=""
        onClick={() => setOpened((n) => n + 1)}
        onPointerEnter={prefetchSearchIndex}
        onFocus={prefetchSearchIndex}
        className={tone === 'brand' ? 'mt-8 flex min-h-11 w-full max-w-md items-center gap-3 rounded-full border border-onbrand/40 px-4 text-start text-sm text-onbrand-soft hover:border-onbrand' : 'well flex min-h-12 w-full max-w-md items-center gap-3 rounded-full px-4 text-start text-sm text-mute'}
      >
        <IconSearch aria-hidden="true" className="size-4" stroke={1.75} />
        Search the docs
      </button>
      {opened > 0 && (
        <React.Suspense fallback={null}>
          <Opener key={opened} />
        </React.Suspense>
      )}
    </>
  );
}
