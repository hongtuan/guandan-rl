// The comment a player writes on the round that just ended (the box in the result dialog).
// There is no button any more: the comment goes into the record file of that round when
// the dialog is closed — the same "说明 / 备注" field the "保存对局" button filled in.
// An empty box saves nothing.
//
// The box is made once and kept: the result dialog is rebuilt every time a new state
// comes in, and what the player typed must not be thrown away by that.
import { T, tr } from './i18n.js';
import { api, h, toast } from './util.js';

// A note on one move of the round (the 复盘 window): the same box as the comment on the
// whole round, but for one step of the replay.
//
// opts: { placeholder, maxlength, onSave }
// onSave(text) is called when the button is pressed; it does the saving and says so
// (the box does not know where the note goes).
export function createNoteBox(opts) {
  const { placeholder, maxlength = 200, onSave } = opts || {};
  let value = '';
  const ta = h('textarea', { class: 'note', rows: 2, maxlength,
    placeholder: placeholder || T('给这一步写点点评…') });
  ta.addEventListener('input', () => { value = ta.value; });
  const btn = h('button', { class: 'btn small' }, T('保存点评'));
  btn.onclick = async () => {
    if (!onSave) return;
    btn.disabled = true;
    try {
      await onSave(value.trim());
    } finally {
      btn.disabled = false;
    }
  };
  const el = h('div', { class: 'field' }, h('div', { class: 'note-row' }, ta, btn));
  return {
    el,
    ta,
    btn,
    get text() { return value; },
    set text(v) { value = v || ''; if (ta.value !== value) ta.value = value; },
  };
}

// opts: { room, token, onSaved }
// returns { el, text, save } — el is the part to put into the dialog, text is what was
// written, save puts it into the record file (and does nothing when the box is empty)
export function createCommentBox(opts) {
  const { room, token, onSaved } = opts || {};
  let value = '';
  let saving = false;   // a save is on its way: do not start a second one
  const ta = h('textarea', { class: 'note', rows: 3, maxlength: 64,
    placeholder: T('给这一局写点点评…') });
  ta.addEventListener('input', () => { value = ta.value; });
  // Save what was written into the record file of the round that just ended. An empty
  // box is not worth a request.
  // The dialog asks twice: the button that sends "下一局" saves, and the dialog's
  // close (the next round opens and closes it) saves again — the second one must
  // not send a second request (it would save the same text twice and say so twice).
  const save = async () => {
    if (saving) return false;      // one save at a time
    const note = value.trim();
    if (!note) return false;
    saving = true;
    try {
      const res = await api.post('/api/room/comment', { room, token, note });
      toast(tr(res.updated ? '点评已保存到这一局的对局文件里' : '点评已保存'), 'ok');
      if (onSaved) onSaved(res, note);
      // saved: do not save it a second time (unless more was written while it saved)
      if (value.trim() === note) {
        value = '';
        if (ta.value !== '') ta.value = '';
      }
      return true;
    } catch (e) {
      toast(tr(e.message), 'err');
      return false;
    } finally {
      saving = false;
    }
  };
  const el = h('div', { class: 'field' },
    h('label', {}, T('记录本局打牌体验(64字以内)')),
    ta);
  return {
    el,
    ta,
    save,
    get text() { return value; },
    set text(v) { value = v || ''; if (ta.value !== value) ta.value = value; },
  };
}
