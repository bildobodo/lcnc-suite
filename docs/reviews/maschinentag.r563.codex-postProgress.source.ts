function postProgress(run: PoolRun, now: boolean): void {
  const progress = Math.min(...run.progress);
  if (run.partialDirty && (now || performance.now() >= run.nextPartialAt)) {
    const partial = poolView(run, "running");
    if (partial) {
      run.partialDirty = false;
      run.nextPartialAt = performance.now() + META_MS;
      self.postMessage({ id: run.id, progress, partial });
      run.posted = progress;
      return;
    }
  }
  if (progress !== run.posted) self.postMessage({ id: run.id, progress });
  run.posted = progress;
}
