/** Root component: bootstraps state, follows the address bar and renders the page. */

import { useEffect, useState } from 'react';

import { AppShell } from '@/components/AppShell';
import { IntroSplash, shouldShowIntro } from '@/components/IntroSplash';
import { Details } from '@/pages/Details';
import { OfflinePreview } from '@/pages/OfflinePreview';
import { Results } from '@/pages/Results';
import { Run } from '@/pages/Run';
import { Landing } from '@/pages/Landing';
import { RealDataRun } from '@/pages/RealDataRun';
import { useQoSenseStore } from '@/store/useQoSenseStore';
import { useSystemThemeWatcher } from '@/theme/useTheme';

export default function App() {
  const [showIntro, setShowIntro] = useState(shouldShowIntro);
  const bootstrap = useQoSenseStore((s) => s.bootstrap);
  const disconnect = useQoSenseStore((s) => s.disconnect);
  const syncFromLocation = useQoSenseStore((s) => s.syncFromLocation);

  // Follow the operating system's light or dark setting, until the reader
  // chooses one of their own.
  useSystemThemeWatcher();
  const bootstrapped = useQoSenseStore((s) => s.bootstrapped);
  const bootstrapError = useQoSenseStore((s) => s.bootstrapError);
  const page = useQoSenseStore((s) => s.page);

  useEffect(() => {
    void bootstrap();
    return () => disconnect();
  }, [bootstrap, disconnect]);

  // Back and Forward change the address bar; the page follows it.
  useEffect(() => {
    syncFromLocation();
    window.addEventListener('popstate', syncFromLocation);
    return () => window.removeEventListener('popstate', syncFromLocation);
  }, [syncFromLocation]);

  if (showIntro) {
    return <IntroSplash onDone={() => setShowIntro(false)} />;
  }

  if (!bootstrapped) {
    return (
      <div className="splash" role="status">
        <span className="splash__title">QoSense</span>
        <span className="splash__note">Connecting to the QoSense server…</span>
      </div>
    );
  }

  // No server: Home and Results still read the published medians bundled with
  // the site, and the three pages that need a live controller say what they
  // do and how to get one, rather than showing an error and nothing else.
  if (bootstrapError) {
    return (
      <AppShell offline>
        {page === 'start' && <Landing />}
        {page === 'results' && <Results />}
        {(page === 'run' || page === 'realdata' || page === 'details') && (
          <OfflinePreview page={page} />
        )}
      </AppShell>
    );
  }

  return (
    <AppShell>
      {page === 'start' && <Landing />}
      {page === 'run' && <Run />}
      {page === 'realdata' && <RealDataRun />}
      {page === 'results' && <Results />}
      {page === 'details' && <Details />}
    </AppShell>
  );
}
