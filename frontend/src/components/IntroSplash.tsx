import { useCallback, useEffect, useRef, useState } from 'react';

const STORAGE_KEY = 'qosense-intro-seen';

export function IntroSplash({ onDone }: { onDone: () => void }) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const [fading, setFading] = useState(false);

  const finish = useCallback(() => {
    if (fading) return;
    setFading(true);
    sessionStorage.setItem(STORAGE_KEY, '1');
    setTimeout(onDone, 800);
  }, [fading, onDone]);

  useEffect(() => {
    const v = videoRef.current;
    if (!v) return;
    v.play().catch(() => {
      // Autoplay blocked — skip straight to the app.
      finish();
    });
  }, [finish]);

  return (
    <div
      className={`intro-splash${fading ? ' intro-splash--fade' : ''}`}
      onClick={finish}
    >
      <video
        ref={videoRef}
        className="intro-splash__video"
        src="/intro.mp4"
        muted
        playsInline
        onEnded={finish}
      />
      <button className="intro-splash__skip" onClick={finish}>
        Skip
      </button>
    </div>
  );
}

export function shouldShowIntro(): boolean {
  if (typeof window === 'undefined') return false;
  try {
    if (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) return false;
  } catch { /* jsdom or SSR — skip the check */ }
  return !sessionStorage.getItem(STORAGE_KEY);
}
