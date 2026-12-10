/**
 * The seven steps QoSense takes for every decision. Defined once: the Home
 * page explains them and the Run page reports each one live.
 */

export const PIPELINE = [
  { title: 'Detect', text: 'Spots each flow from packet sizes and timing, never content.' },
  { title: 'Classify', text: 'Model 1 sorts each flow: call, game, video, download or web.' },
  { title: 'Predict', text: 'Model 2 forecasts congestion a few seconds ahead. Mode 4 only.' },
  { title: 'Decide', text: 'Scores each traffic profile and picks the lowest cost.' },
  { title: 'Safety check', text: 'Fixed rules can block any change, whatever a model says.' },
  { title: 'Apply', text: 'Installs the profile in Linux traffic control and reads it back.' },
  { title: 'Verify', text: 'Measures delay again and undoes a change that made it worse.' },
] as const;

export type PipelineStepTitle = (typeof PIPELINE)[number]['title'];
