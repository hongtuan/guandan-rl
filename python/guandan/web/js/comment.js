// The comment a player writes on the round that just ended (the 点评 box in the result
// dialog). Clicking 点评 puts the comment into the record file of that round — the same
// "说明 / 备注" field the "保存对局" button fills in.
//
// The box is made once and kept: the result dialog is rebuilt every time a new state
// comes in, and what the player typed must not be thrown away by that.
import { T, tr } from './i18n.js';
import { api, h, toast } from './util.js';

// opts: { room, token, onSaved }
// returns { el, text } — el is the part to put into the dialog, text is what was written
export function createCommentBox(opts) {
  const { room, token, onSaved } = opts || {};
  let value = '';
  const ta = h('textarea', { class: 'note', rows: 3, maxlength: 2000,
    placeholder: T('给这一局写点点评…') });
  ta.addEventListener('input', () => { value = ta.value; });
  const btn = h('button', { class: 'btn small' }, T('点评'));
  btn.onclick = async () => {
    const note = value.trim();
    if (!note) { toast(tr('点评不能为空'), 'err'); return; }
    btn.disabled = true;
    try {
      const res = await api.post('/api/room/comment', { room, token, note });
      toast(tr(res.updated ? '点评已保存到这一局的对局文件里' : '点评已保存'), 'ok');
      if (onSaved) onSaved(res, note);
    } catch (e) {
      toast(tr(e.message), 'err');
    } finally {
      btn.disabled = false;
    }
  };
  const el = h('div', { class: 'field' },
    h('label', {}, T('本局点评')),
    ta,
    h('div', { class: 'actions' }, btn));
  return {
    el,
    ta,
    get text() { return value; },
    set text(v) { value = v || ''; if (ta.value !== value) ta.value = value; },
  };
}
