// Choose once on page load. Keyboard opening/rotation must never reconnect a
// terminal. An explicit selector change is the only in-page client switch.
function resolveMode(preference, coarsePointer, width) {
  if (preference === 'desktop' || preference === 'mobile') return preference;
  return coarsePointer && width <= 1024 ? 'mobile' : 'desktop';
}

export {resolveMode};
