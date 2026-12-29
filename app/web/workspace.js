// A page opened before the PM workspace became ES modules (pm-workspace/) still loads this script
// when PM view turns on. Its module map may already hold that release's devbox/ui, which the current
// workspace modules can't run against, so turning PM view on reloads it as a current page.
// TODO: remove once no page from before the module split can still be open.
window.devboxWorkspace = {
  start() {
    location.reload();
  },
  select() {},
  openMessages() {},
  registerPrBadge() {},
};
