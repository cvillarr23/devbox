// Work: the session's title, work item (a GitHub issue or a Jira key) and tracked PRs, the same
// fields `devbox session set` and the session_set MCP tool write. One Save sends only what the
// form changed, so an agent recording a PR meanwhile is not overwritten, and the card and rail
// update from the same meta change.
import {html, useState, useEffect, useRef, Field, Input, Button, IconButton, Icon, Empty} from 'devbox/ui';
import {emptyForm, shownPrs, withPr, withoutPr, workBody} from '../ui/session/work-model.js';

const POLL_MS = 10000;

function Work({ctx, open}) {
  const [meta, setMeta] = useState(ctx.meta);
  const [form, setForm] = useState(() => emptyForm(ctx.meta));
  const [prText, setPrText] = useState('');
  const [prError, setPrError] = useState('');
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const dirty = useRef(false);
  const ticket = useRef(0);

  useEffect(
    () =>
      ctx.onMetaChange((m) => {
        setMeta(m);
        // An untouched form follows the stored values; an edited one keeps the user's changes.
        if (!dirty.current) setForm(emptyForm(m));
      }),
    [],
  );
  // An agent or `devbox session set` may change these meanwhile; read them while unfolded.
  useEffect(() => {
    if (!open) return undefined;
    return ctx.poll(async () => {
      try {
        await ctx.refreshMeta();
      } catch (e) {
        /* the next poll retries */
      }
    }, POLL_MS);
  }, [open]);
  // A save that finishes after the widget is gone must not touch it.
  useEffect(
    () => () => {
      ticket.current = -1;
    },
    [],
  );

  const edit = (next) => {
    dirty.current = true;
    setSaved(false);
    setForm(next);
  };
  const addPr = () => {
    if (saving || !prText.trim()) return;
    const result = withPr(meta, form, prText);
    setPrError(result.error || '');
    if (result.error) return;
    edit(result.form);
    setPrText('');
  };
  const body = workBody(meta, form);
  const save = async () => {
    if (!body) return;
    const mine = ++ticket.current;
    setSaving(true);
    setError('');
    let result;
    try {
      result = await ctx.api('/work', {method: 'POST', body});
    } catch (e) {
      result = {ok: false, data: {error: 'could not reach devbox'}};
    }
    if (mine !== ticket.current) return;
    if (!result.ok) {
      setSaving(false);
      setError((result.data && result.data.error) || 'Could not save');
      return;
    }
    dirty.current = false;
    setSaved(true);
    // The refresh resets the untouched form through onMetaChange; the POST's answer is the
    // fallback. The form stays locked until then, so no newer edit can be replaced.
    try {
      await ctx.refreshMeta();
    } catch (e) {
      setMeta({...meta, ...result.data});
      setForm(emptyForm({...meta, ...result.data}));
    } finally {
      if (mine === ticket.current) setSaving(false);
    }
  };

  const prs = shownPrs(meta, form);
  return html`
    <form
      class="dx-stack"
      style="padding:var(--s-4) var(--pad-x)"
      onSubmit=${(e) => {
        e.preventDefault();
        save();
      }}
    >
      <${Field} id="work-title" label="Title" hint="Shown on the dashboard card and the browser tab">
        <${Input}
          id="work-title"
          value=${form.title}
          placeholder=${ctx.session}
          maxlength="80"
          disabled=${saving}
          onInput=${(v) => edit({...form, title: v})}
        />
      <//>
      <${Field}
        id="work-issue"
        label="Work item"
        hint="A GitHub issue (12 or owner/repo#12) or a Jira key such as JIRA-214. Empty clears it."
      >
        <${Input}
          id="work-issue"
          value=${form.issue}
          placeholder="acme/web#12"
          disabled=${saving}
          onInput=${(v) => edit({...form, issue: v})}
        />
      <//>
      <div class="dx-field">
        <label for="work-pr">Pull requests</label>
        ${
          prs.length
            ? html`
                <ul class="dx-list" style="list-style:none;margin:0;padding:0">
                  ${prs.map(
                    (ref) => html`
                      <li key=${ref} class="dx-row" style="padding-inline:0">
                        <span class="lead"><${Icon} n="pr" /></span>
                        <span class="main">
                          <span class="tt dx-pr"><span class="ref">${ref}</span></span>
                        </span>
                        <span class="trail">
                          <${IconButton}
                            icon="x"
                            label=${'Stop tracking ' + ref}
                            disabled=${saving}
                            onClick=${() => edit(withoutPr(meta, form, ref))}
                          />
                        </span>
                      </li>
                    `,
                  )}
                </ul>
              `
            : html`
                <${Empty} title="No pull requests tracked" />
              `
        }
        <div style="display:grid;grid-template-columns:minmax(0,1fr) auto;gap:var(--s-3)">
          <${Input}
            id="work-pr"
            value=${prText}
            placeholder="owner/repo#N"
            disabled=${saving}
            aria-describedby="work-pr-msg"
            onInput=${(v) => {
              setPrText(v);
              setPrError('');
            }}
            onKeyDown=${(e) => {
              if (e.key === 'Enter') {
                e.preventDefault();
                addPr();
              }
            }}
          />
          <${Button} disabled=${saving} onClick=${addPr}>Add<//>
        </div>
        <span class=${prError ? 'err' : 'hint'} id="work-pr-msg" role=${prError ? 'alert' : undefined}>
          ${prError || "Devbox watches each PR's checks and review"}
        </span>
      </div>
      ${
        error &&
        html`
          <span class="dx-field"><span class="err" role="alert">${error}</span></span>
        `
      }
      <div style="display:flex;gap:var(--s-3);align-items:center">
        <${Button} variant="primary" type="submit" loading=${saving} disabled=${!body}>Save<//>
        ${
          saved &&
          html`
            <span class="hint" role="status">Saved</span>
          `
        }
      </div>
    </form>
  `;
}

devbox.registerWidget({id: 'work', title: 'Work', order: 15, component: Work});
