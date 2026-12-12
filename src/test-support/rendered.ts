import type TestRenderer from 'react-test-renderer';
import { Button } from '@/components';

/** The rendered `Button`s with this label. */
export function buttonsLabelled(tree: TestRenderer.ReactTestRenderer, label: string) {
  return tree.root.findAll((n) => n.type === Button && n.props.label === label);
}

/** Every string rendered under `node`, joined with spaces. */
export function textIn(node: TestRenderer.ReactTestInstance) {
  return node
    .findAll((n) => typeof n.props.children === 'string')
    .map((n) => n.props.children as string)
    .join(' ');
}
