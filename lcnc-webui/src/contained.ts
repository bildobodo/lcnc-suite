// A part whose update can fail without ending its parent's (24.12.2026: a
// throw inside the timeline's update went raw through App's own patch — every
// part after the viewer lost its instance and kept its last state: the E-Stop
// key read "Reset" on a running machine).
//
// Vue updates a child INSIDE its parent's patch, and neither a watcher's
// source that throws there nor a failed DOM step is caught on the way up. The
// wrapped part takes its props from a ref instead: the parent's patch ends at
// this component, whose own content never changes, and the part's update is a
// job of its own in the same flush — a throw there ends that job, reported
// through app.config.errorHandler (displayGuard.ts).
//
// For a part placed without directives of its own (v-show on it would run its
// update in the parent's patch again).
import { defineComponent, h, onBeforeUpdate, shallowRef, type Component } from "vue";

export function contained(part: Component, name: string): Component {
  return defineComponent({
    name: `Contained${name}`,
    inheritAttrs: false,
    setup(_, { attrs, expose }) {
      const given = shallowRef<Record<string, unknown>>({ ...attrs });
      const inner = shallowRef<Record<string, unknown> | null>(null);
      onBeforeUpdate(() => { given.value = { ...attrs }; });
      const Body = defineComponent({ name: `${name}Body`, inheritAttrs: false,
        setup: () => () => h(part, { ...given.value, ref: inner }) });
      // the part's own exposed functions, reached through the parent's ref
      expose(new Proxy({}, { get: (_t, k) => inner.value?.[k as string], has: (_t, k) => !!inner.value && k in inner.value }));
      return () => h(Body);
    },
  });
}
