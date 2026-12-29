// Measures how often the web view draws, for the app's log.

const LONG_ENOUGH = 2000; // ms

/** The median time between TIMES in ms, or null when there are fewer than two. */
export function medianStep(times) {
  const steps = times.slice(1).map((time, i) => time - times[i]);
  steps.sort((a, b) => a - b);
  return steps.length ? steps[Math.floor(steps.length / 2)] : null;
}

function frames() {
  const times = [];
  return new Promise((resolve) => {
    const next = (now) => {
      times.push(now);
      if (now - times[0] < LONG_ENOUGH) requestAnimationFrame(next);
      else resolve(times);
    };
    requestAnimationFrame(next);
  });
}

/** Tells the core once. It asks for frames for two seconds and then stops, because drawing costs power. */
export async function logFrameTime() {
  const milliseconds = medianStep(await frames());
  await window.__TAURI__.core.invoke('frame_time', {milliseconds});
}
