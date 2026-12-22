// A page opened before the PM workspace became ES modules (pm-workspace/) still loads this script
// when PM view turns on, and the gateway serves it the current files: hand that page the module's
// start. Pages loaded since then import pm-workspace/index.js themselves, and a reload drops this.
// TODO: remove once no page from before the module split can still be open.
(function () {
  const ready = import('./pm-workspace/index.js');  // resolved against this script's own (tagged) URL
  const later = (name) => (...args) => ready.then(() => window.devboxWorkspace[name](...args));
  window.devboxWorkspace = {start: later('start'), select: later('select'), openMessages: later('openMessages'), registerPrBadge: later('registerPrBadge')};
})();
