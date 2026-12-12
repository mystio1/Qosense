/**
 * An illustration of the idea, not a measurement: in a single shared queue the
 * call's small packets wait behind the download's large ones; with QoSense the
 * call has its own lane. It is pure CSS motion and says so in its caption.
 */

import type { CSSProperties } from 'react';

import { Reveal } from '@/components/Motion';

const BULK = [0, 1, 2, 3, 4, 5, 6, 7, 8];

function Lane({ title, text, protectedCall }: { title: string; text: string; protectedCall: boolean }) {
  return (
    <div className={`lane${protectedCall ? ' lane--with' : ''}`}>
      <div className="lane__head">
        <span className="lane__title">{title}</span>
        <span className="lane__text">{text}</span>
      </div>
      <div className="lane__road" aria-hidden="true">
        <div className="lane__track lane__track--bulk">
          {BULK.map((i) => (
            <span key={i} className="packet packet--bulk" style={{ '--n': i } as CSSProperties} />
          ))}
        </div>
        <div className="lane__track lane__track--call">
          {[0, 1, 2].map((i) => (
            <span key={i} className="packet packet--call" style={{ '--n': i } as CSSProperties} />
          ))}
        </div>
        <span className="lane__gate" />
      </div>
    </div>
  );
}

export function PacketLanes() {
  return (
    <Reveal className="lanes">
      <Lane
        title="One shared queue"
        text="The call waits behind the download."
        protectedCall={false}
      />
      <Lane title="With QoSense" text="The call keeps its place in the line." protectedCall />
      <p className="lanes__caption">An illustration of the idea, not a measurement.</p>
    </Reveal>
  );
}
