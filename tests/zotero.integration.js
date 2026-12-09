/* Runs only from the separate developer extension, never packaged for release. */
(async function () {
  const file = PathUtils.join(Zotero.Profile.dir, "rmb-test.json");
  const config = await IOUtils.readJSON(file);
  const result = {version: Zotero.version, profile: Zotero.Profile.dir, checks: []};
  const save = () => IOUtils.writeJSON(config.report, result);
  const check = (name, value) => { result.checks.push({name, passed: !!value}); if(!value)throw new Error(name); };
  try {
    await Zotero.uiReadyPromise;
    check("separate library", Zotero.DataDirectory.dir === config.library);
    const parent = new Zotero.Item("journalArticle");
    parent.setField("title", "Research Max isolated integration fixture");
    await parent.saveTx();
    const left = await Zotero.Attachments.importFromFile({file: config.pdf, parentItemID: parent.id});
    const right = await Zotero.Attachments.importFromFile({file: config.translation || config.pdf, parentItemID: parent.id});
    result.attachments = [left.key, right.key]; await save();
    const state = await Zotero.ResearchMaxBilingual.openPair(Zotero.getMainWindow(), left, right, {issues: []});
    check("left reader ready", state.leftAdapter.ready);
    check("right reader ready", state.rightAdapter.ready);
    check("left scroll container", state.leftAdapter.getScrollContainer());
    check("right scroll container", state.rightAdapter.getScrollContainer());
    result.dimensions = [state.leftBrowser.getBoundingClientRect().width, state.rightBrowser.getBoundingClientRect().width];
    check("two visible panes", result.dimensions.every(x=>x>=200));
    // PDF.js creates the scroll containers before the page divs have dimensions.
    const waitUntil = async predicate => {
      const end = Date.now() + 15000;
      do {
        if (predicate()) return true;
        await Zotero.Promise.delay(100);
      } while (Date.now() < end);
      return false;
    };
    check("both PDFs have scrollable pages", await waitUntil(() =>
      [state.leftAdapter, state.rightAdapter].every(adapter => adapter.getScrollFraction() !== null)));
    await Promise.all([state.leftAdapter, state.rightAdapter].map(adapter => adapter.getPdfViewer()?.pagesPromise));
    check("scroll baselines initialized", await waitUntil(() =>
      state.lastLeftFraction != null && state.lastRightFraction != null && !state.zoomSettling && !state.mirrorGuard));
    const target = {pageIndex: 3, fraction: .32};
    const matches = anchor => anchor && anchor.pageIndex === target.pageIndex &&
      Math.abs(anchor.fraction - target.fraction) < .025;
    check("left page navigation", state.leftAdapter.setPageAnchor(target));
    const synchronized = await waitUntil(() => matches(state.leftAdapter.getPageAnchor()) &&
      matches(state.rightAdapter.getPageAnchor()));
    result.anchors = [state.leftAdapter.getPageAnchor(), state.rightAdapter.getPageAnchor()];
    check("scroll synchronization", synchronized);
    const sync = [...state.container.querySelectorAll('button')].find(button => button.textContent === '同步：开');
    sync.click();
    const independent = {pageIndex: 6, fraction: .5};
    state.leftAdapter.setPageAnchor(independent);
    const reached = await waitUntil(() => state.leftAdapter.getPageAnchor()?.pageIndex === independent.pageIndex);
    // Observe past the polling interval so a queued mirror would be visible.
    await Zotero.Promise.delay(700);
    result.independentAnchors = [state.leftAdapter.getPageAnchor(), state.rightAdapter.getPageAnchor()];
    check("independent reading", reached && state.syncPaused &&
      result.independentAnchors[0]?.pageIndex === independent.pageIndex && matches(result.independentAnchors[1]));
    sync.click();
    for (const [side, item] of [["left",left],["right",right]]) {
      const reader=state[side+"Browser"].contentWindow.wrappedJSObject._reader;
      result[side+"ReaderKeys"]=Object.keys(reader);
      result[side+"AnnotationManagerKeys"]=Object.keys(reader._annotationManager||{});
      const annotation={type:"highlight",color:"#ffd400",text:"integration annotation",comment:side,
        pageLabel:"1",sortIndex:"00000|000001|00000",position:{pageIndex:0,rects:[[72,700,180,712]]},tags:[]};
      if(reader._annotationManager?.addAnnotation){
        const win = state[side+"Browser"].contentWindow;
        const saved = reader._annotationManager.addAnnotation(Components.utils.cloneInto(annotation, win));
        check(side+" annotation saved to correct attachment", await waitUntil(() =>
          Zotero.Items.getByLibraryAndKey(item.libraryID, saved.id)?.parentID === item.id));
      }
      else check(side+" annotation API available",false);
    }
    result.completed=true;
  } catch (error) { result.error=String(error);result.stack=error.stack; }
  await save();
})();
