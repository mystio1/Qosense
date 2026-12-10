/** Root component: bootstraps state, follows the address bar and renders the page. */

import { useEffect } from 'react';

import { AppShell } from '@/components/AppShell';
import { Button } from '@/components/primitives';
import { Details } from '@/pages/Details';
import { Results } from '@/pages/Results';
import { Run } from '@/pages/Run';
import { Landing } from '@/pages/Landing';
import { RealDataRun } from '@/pages/RealDataRun';
import { useQoSenseStore } from '@/store/useQoSenseStore';
import { useSystemThemeWatcher } from '@/theme/useTheme';

export default function App() {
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

  if (!bootstrapped) {
    return (
      <div className="splash" role="status">
        <span className="splash__title">QoSense</span>
        <span className="splash__note">Connecting to the QoSense server…</span>
      </div>
    );
  }

  if (bootstrapError) {
    return (
      <div className="splash" role="alert">
        <span className="splash__title">The QoSense server is not answering</span>
        <p className="splash__note">
          The dashboard shows no values rather than placeholder ones. Start the server with{' '}
          <code>npm run dev</code> from the project folder, then try again.
        </p>
        <p className="splash__note small">{bootstrapError}</p>
        <Button
          variant="primary"
          onClick={() => {
            useQoSenseStore.setState({ bootstrapped: false, bootstrapError: null });
            void bootstrap();
          }}
        >
          Try again
        </Button>
      </div>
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
