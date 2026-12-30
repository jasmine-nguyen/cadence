import { act, type ReactTestRenderer } from 'react-test-renderer';

const trees: ReactTestRenderer[] = [];
afterEach(() => act(() => trees.splice(0).forEach((tree) => tree.unmount())));

/** Unmounts `tree` once the test ends, so a screen still polling stops and Jest can exit. Returns `tree`. */
export function unmountAfterTest(tree: ReactTestRenderer) {
  trees.push(tree);
  return tree;
}
