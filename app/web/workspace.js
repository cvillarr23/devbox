// A page opened before the PM workspace became ES modules (pm-workspace/) still loads this script
// when PM view turns on, and the gateway serves it the current files: hand that page the module's
// start. Pages loaded since then import pm-workspace/index.js themselves, and a reload drops this.
// TODO: remove once no page from before the module split can still be open.
(function () {
  const here = document.currentScript.src;  // the tagged URL; the files below resolve against it
  // The rail's PR pills need home-model.js, which such a page never loaded.
  const homeModel = new Promise((resolve) => {
    const s = document.createElement('script');
    s.src = new URL('home-model.js', here).href;
    s.onload = s.onerror = resolve;
    document.head.append(s);
  });
  const ready = homeModel.then(() => import(new URL('pm-workspace/index.js', here).href));
  const later = (name) => (...args) => ready.then(() => window.devboxWorkspace[name](...args));
  window.devboxWorkspace = {start: later('start'), select: later('select'), openMessages: later('openMessages'), registerPrBadge() {}};  // PR pills are the overridable pr-badge now
})();
