"""Remote bootstrap entrypoint; receives the helper archive on stdin."""
import base64,fcntl,io,os,pathlib,shlex,shutil,sys,tarfile
if sys.version_info<(3,10): raise SystemExit("python3 on the target is %d.%d; devbox needs 3.10 or newer (set the environment's path to put a newer one first)"%sys.version_info[:2])
root=pathlib.Path.home()/".local/share/devbox"
missing=[x for x in ("python3","zellij") if not shutil.which(x)]
if missing: raise SystemExit("Install required dependencies first: "+", ".join(missing))
search=os.pathsep.join(p for p in os.environ.get("PATH", "").split(os.pathsep) if pathlib.Path(p).expanduser().resolve() != (root/"bin").resolve())
codex=shutil.which("codex",path=search)
data=base64.b64decode(sys.stdin.read())

def lock(parent):
 """Held until exit: the worker entrypoint and a gateway can install at the same time."""
 handle=open(parent/"devbox.lock","w")
 fcntl.flock(handle,fcntl.LOCK_EX)
 return handle

def beside(live,kind):
 return live.with_name(f"{live.name}.{kind}-{os.getpid()}")

def recover(live):
 """Put back the tree a killed install had moved aside, then delete what such installs left."""
 aside=sorted(live.parent.glob(live.name+".old-*"),key=lambda p: p.stat().st_mtime)
 if aside and not live.exists(): aside.pop().rename(live)
 for leftover in [*aside,*live.parent.glob(live.name+".new-*")]:
  shutil.rmtree(leftover,ignore_errors=True)

def keep_bin(live,stage):
 """Carry over the wrappers: this run writes no codex one if it finds no codex."""
 if (live/"bin").is_dir():
  shutil.copytree(live/"bin",stage/"bin",symlinks=True)
  stale=stage/"bin/pi"
  if stale.is_symlink() or stale.is_file(): stale.unlink()
  elif stale.exists(): shutil.rmtree(stale)

def unpack(stage):
 with tarfile.open(fileobj=io.BytesIO(data),mode="r:gz") as t:
  for m in t.getmembers():
   if m.name.startswith("/") or ".." in pathlib.Path(m.name).parts or m.issym() or m.islnk(): raise SystemExit("Invalid archive")
  t.extractall(stage)

def script(path,text):
 path.write_text(text)
 path.chmod(0o755)

def codex_wrapper():
 real=codex
 if pathlib.Path(real).resolve()==pathlib.Path("/opt/devbox/bin/codex").resolve():
  real="/usr/local/bin/codex"
 executable=shlex.quote(real)
 return "#!/bin/sh\nfor arg in \"$@\"; do\n  if [ \"$arg\" = --no-daemon ]; then exec "+executable+" \"$@\"; fi\ndone\nexec "+executable+" --no-daemon \"$@\"\n"

def write_wrappers(folder):
 """Written into the staged tree, but they name the paths under the live one."""
 folder.mkdir(exist_ok=True)
 for name in ("devbox","devbox-open","devbox-notes","devbox-session","devbox-msg"):
  script(folder/name,"#!/bin/sh\nexport DEVBOX_REMOTE=1\nexec python3 "+shlex.quote(str(root/"cli.py"))+" "+name+" \"$@\"\n")
 if codex: script(folder/"codex",codex_wrapper())
 script(folder/"xdg-open","#!/bin/sh\nexec "+shlex.quote(str(root/"bin/devbox-open"))+" \"$@\"\n")

def swap(stage,live):
 """Two renames, so a reader sees a whole tree, old or new (or, between them, none)."""
 old=beside(live,"old")
 if live.exists(): live.rename(old)
 try: stage.rename(live)
 except OSError:
  if old.exists(): old.rename(live)
  raise
 shutil.rmtree(old,ignore_errors=True)

def replace(live):
 """Build the new tree beside the live one, which stays untouched if anything fails."""
 stage=beside(live,"new")
 try:
  stage.mkdir()
  keep_bin(live,stage)
  unpack(stage)
  write_wrappers(stage/"bin")
  swap(stage,live)
 finally:
  shutil.rmtree(stage,ignore_errors=True)

# A helper directory the user symlinked elsewhere is replaced where it points, so the link stays.
live=root.resolve()
live.parent.mkdir(parents=True,exist_ok=True)
held=lock(live.parent)
recover(live)
replace(live)
sys.path.insert(0,str(root))
from devbox.install.bootstrap import install_hooks
notes=install_hooks(root,pathlib.Path.home(),remote_control=(sys.argv[1:2]!=["0"]),chrome=(sys.argv[2:3]!=["0"]),python=shutil.which("python3") or "python3",kind="helper")
for note in notes:
 print("Skipped: "+note)
print("Installed helper and user hooks. Review Codex hooks with /hooks before relying on status.")
