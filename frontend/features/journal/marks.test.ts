import { describe as suite, expect, it } from "vitest";

import type { JournalMark } from "@/lib/api/types";
import { describe, editorReducer, initialState, length, MAX_MARKS, moved, newMark, numberOf, POINTS_OF, sameMarks } from "./marks";

const mark = (id: string, overrides: Partial<JournalMark> = {}): JournalMark => ({ id, side: "left", tool: "x", points: [[0.5, 0.5]], ...overrides });

suite("the mark editor's history", () => {
  it("adds, replaces and removes marks, and every step can be undone and redone", () => {
    let state = initialState();
    state = editorReducer(state, { type: "add", mark: mark("a") });
    state = editorReducer(state, { type: "add", mark: mark("b") });
    state = editorReducer(state, { type: "replace", mark: mark("a", { points: [[0.1, 0.1]], number: 1 }) });
    state = editorReducer(state, { type: "remove", id: "b" });
    expect(state.marks).toEqual([mark("a", { points: [[0.1, 0.1]], number: 1 })]);

    state = editorReducer(state, { type: "undo" });
    expect(state.marks.map((m) => m.id)).toEqual(["a", "b"]);
    state = editorReducer(state, { type: "undo" });
    expect(state.marks).toEqual([mark("a", { number: 1 }), mark("b", { number: 2 })]);
    state = editorReducer(state, { type: "redo" });
    expect(state.marks[0].points).toEqual([[0.1, 0.1]]);
  });

  it("typing a note is one undo step, however many keystrokes, and any other step ends it", () => {
    let state = editorReducer(initialState(), { type: "add", mark: mark("a") });
    for (const note of ["S", "So", "Sor", "Sore"]) state = editorReducer(state, { type: "note", id: "a", note });
    expect(state.marks[0].note).toBe("Sore");
    expect(state.past).toHaveLength(2); // the add, and the note
    state = editorReducer(state, { type: "undo" });
    expect(state.marks[0].note).toBeUndefined(); // the whole note is gone in one step, the mark stays
    state = editorReducer(state, { type: "redo" });
    state = editorReducer(state, { type: "replace", mark: { ...state.marks[0], points: [[0.1, 0.1]] } });
    state = editorReducer(state, { type: "note", id: "a", note: "Sore, warm" });
    expect(state.past).toHaveLength(4); // moving the mark ended the typing: the next note starts a new step
  });

  it("a blank note and no note are the same mark, so an untouched entry does not look changed", () => {
    expect(sameMarks([mark("a")], [mark("a", { note: "" })])).toBe(true);
    expect(sameMarks([mark("a", { note: null })], [mark("a", { note: "  " })])).toBe(true);
    expect(sameMarks([mark("a")], [mark("a", { note: "Sore" })])).toBe(false);
    expect(sameMarks([mark("a")], [mark("a", { thick: false })])).toBe(true);
    expect(sameMarks([mark("a")], [mark("a", { thick: true })])).toBe(false);
  });

  it("a new step clears what could be redone, and undo or redo with nothing to do changes nothing", () => {
    let state = editorReducer(initialState(), { type: "add", mark: mark("a") });
    state = editorReducer(state, { type: "undo" });
    expect(state.future).toHaveLength(1);
    state = editorReducer(state, { type: "add", mark: mark("b") });
    expect(state.future).toEqual([]);
    const same = initialState([mark("z")]);
    expect(editorReducer(same, { type: "undo" })).toBe(same);
    expect(editorReducer(same, { type: "redo" })).toBe(same);
    expect(editorReducer(same, { type: "remove", id: "missing" })).toBe(same);
  });

  it("refuses a mark beyond the limit the backend would refuse, and loading starts a fresh history", () => {
    const full = initialState(Array.from({ length: MAX_MARKS }, (_, index) => mark(`m${index}`)));
    expect(editorReducer(full, { type: "add", mark: mark("one-too-many") })).toBe(full);
    const loaded = editorReducer(editorReducer(initialState(), { type: "add", mark: mark("a") }), { type: "load", marks: [mark("b")] });
    expect(loaded).toEqual({ marks: [mark("b", { number: 1 })], past: [], future: [] });
  });
});

suite("mark numbers (so the notes can say 'mark 3')", () => {
  it("numbers the marks 1, 2, 3 by their place, so the numbers only count the marks that are there", () => {
    let state = initialState();
    for (const id of ["a", "b", "c"]) state = editorReducer(state, { type: "add", mark: mark(id) });
    expect(state.marks.map((m) => m.number)).toEqual([1, 2, 3]);
    state = editorReducer(state, { type: "remove", id: "b" });
    expect(state.marks.map((m) => [m.id, m.number])).toEqual([["a", 1], ["c", 2]]); // c is mark 2 now
    state = editorReducer(state, { type: "add", mark: mark("d") });
    expect(state.marks.map((m) => m.number)).toEqual([1, 2, 3]);
    state = editorReducer(state, { type: "replace", mark: { ...state.marks[1], points: [[0.9, 0.9]] } });
    expect(state.marks.map((m) => m.number)).toEqual([1, 2, 3]); // moving a mark keeps its place
  });

  it("starts again at 1 when every mark has been deleted, also across undo and redo", () => {
    let state = initialState();
    for (const id of ["a", "b", "c"]) state = editorReducer(state, { type: "add", mark: mark(id) });
    for (const id of ["a", "b", "c"]) state = editorReducer(state, { type: "remove", id });
    expect(editorReducer(state, { type: "add", mark: mark("d") }).marks.map((m) => m.number)).toEqual([1]); // not 4
    state = editorReducer(state, { type: "undo" }); // c is back, alone
    expect(state.marks.map((m) => [m.id, m.number])).toEqual([["c", 1]]);
    state = editorReducer(state, { type: "undo" });
    expect(state.marks.map((m) => [m.id, m.number])).toEqual([["b", 1], ["c", 2]]);
  });

  it("renumbers an old draft that has gaps and ignores a number a mark arrives with; a mark from before numbers falls back to its place", () => {
    const state = initialState([mark("a", { number: 1 }), mark("c", { number: 3 }), mark("z", { number: 9 })]);
    expect(state.marks.map((m) => m.number)).toEqual([1, 2, 3]);
    expect(editorReducer(state, { type: "add", mark: mark("given", { number: 9 }) }).marks[3].number).toBe(4);
    expect(numberOf(mark("old"), [mark("old")])).toBe(1); // the finalized view still uses a stored number, or the place when there is none
  });
});

suite("comparing marks", () => {
  it("treats the same marks in another key order as the same, and any real difference as a change", () => {
    const written = mark("a", { number: 1, tool: "arrow", points: [[0.1, 0.2], [0.3, 0.4]] });
    const reordered = { points: [[0.1, 0.2], [0.3, 0.4]], tool: "arrow", side: "left", number: 1, id: "a" } as JournalMark; // the backend's order
    expect(sameMarks([written], [reordered])).toBe(true);
    expect(sameMarks([written], [{ ...written, number: 2 }])).toBe(false);
    expect(sameMarks([written], [{ ...written, points: [[0.1, 0.2], [0.3, 0.41]] }])).toBe(false);
    expect(sameMarks([written], [])).toBe(false);
    expect(sameMarks([], [])).toBe(true);
  });
});

suite("mark geometry", () => {
  it("moves a mark without changing its shape and stops at the edges of the diagram", () => {
    const arrow = mark("a", { tool: "arrow", points: [[0.2, 0.2], [0.4, 0.3]] });
    const shifted = moved(arrow, 0.1, 0.1).points;
    expect(shifted[0][0]).toBeCloseTo(0.3);
    expect(shifted[1][1]).toBeCloseTo(0.4);
    const stuck = moved(arrow, 5, -5);
    expect(stuck.points[0][0]).toBeCloseTo(0.8); // the right end reached 1
    expect(stuck.points[1][0]).toBeCloseTo(1);
    expect(stuck.points[0][1]).toBeCloseTo(0);
    expect(length(stuck)).toBeCloseTo(length(arrow));
  });

  it("makes marks inside the diagram with the right number of points and names them", () => {
    const outside = newMark("x", "right", [[1.4, -0.2]]);
    expect(outside.points).toEqual([[1, 0]]);
    expect(outside.id).toMatch(/^[0-9a-f-]{36}$/);
    expect(POINTS_OF).toEqual({ line: 2, arrow: 2, x: 1, o: 1 });
    expect(describe(mark("a", { side: "right", tool: "o", points: [[0.25, 0.75]] }))).toBe("O");
    expect(describe(mark("a", { tool: "arrow", points: [[0, 0], [1, 1]] }))).toBe("Arrow");
  });
});
