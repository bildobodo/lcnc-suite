// A text that is typed before it is handed over (settings package 5c, Codex
// R793 MT793-01): from its first change the text and what it was typed ON are
// one open entry. The server's settings read meanwhile leave it alone; the one
// hand-over saves it on that basis, so a value changed elsewhere since then is
// never replaced (confirmedSaves.ts). A disarm, an ended binding or a field
// that goes away drops both — nothing of it runs later.
import { ref, type Ref } from "vue";
import { onShown, shownNow, type ShownForms } from "./confirmedSaves";

export interface TextEntry {
  text: Ref<string>;
  /** Typed and not handed over. */
  open: Readonly<Ref<boolean>>;
  input: (value: string) => void;
  handOver: () => void;
  /** The section was read again. */
  follow: () => void;
  drop: () => void;
}
/** `unsaved`: the shown text was not saved, whatever stopped it — entering it
 *  again is a new try. */
export function textEntry(read: () => string, save: (value: string) => void, unsaved: () => boolean): TextEntry {
  const text = ref(read());
  const open = ref(false);
  let basis: ShownForms | null = null;
  const end = () => { const b = basis; basis = null; open.value = false; return b; };
  return {
    text, open,
    input(value) {
      if (!open.value) { basis = shownNow(); open.value = true; }
      text.value = value;
    },
    handOver() {
      if (!open.value) return;
      const b = end();
      // typed back to what the form showed: nothing was entered
      if (text.value !== read() || unsaved()) onShown(b, () => save(text.value));
      text.value = read();
    },
    follow() { if (!open.value) text.value = read(); },
    drop() { end(); text.value = read(); },
  };
}
