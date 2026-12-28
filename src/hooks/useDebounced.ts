import { useEffect, useRef } from "react";

export type Debounced<T> = ((v: T) => void) & { cancel: () => void };

/** Calls `fn` once the value stopped changing for `ms`; sliders fire on every step. A value still
 * waiting when the component goes away (the panel closes) is sent right then, not dropped. */
export function useDebounced<T>(fn: (v: T) => void, ms = 300): Debounced<T> {
  const timer = useRef<number | null>(null);
  const pending = useRef<{ v: T } | null>(null);
  const latest = useRef(fn);
  latest.current = fn;
  useEffect(() => () => {
    if (timer.current) window.clearTimeout(timer.current);
    if (pending.current) latest.current(pending.current.v);
  }, []);
  const send = ((v: T) => {
    if (timer.current) window.clearTimeout(timer.current);
    pending.current = { v };
    timer.current = window.setTimeout(() => {
      timer.current = null;
      pending.current = null;
      latest.current(v);
    }, ms);
  }) as Debounced<T>;
  send.cancel = () => {
    if (timer.current) window.clearTimeout(timer.current);
    timer.current = null;
    pending.current = null;
  };
  return send;
}
