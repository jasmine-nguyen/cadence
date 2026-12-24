import type TestRenderer from 'react-test-renderer';
import { Button } from '@/components';

/** The rendered `Button`s with this label. */
export function buttonsLabelled(tree: TestRenderer.ReactTestRenderer, label: string) {
  return tree.root.findAll((n) => n.type === Button && n.props.label === label);
}

/** The first pressable under `root` with this accessibility label. */
export function pressableLabelled(root: TestRenderer.ReactTestInstance, label: string) {
  return root.findAll((n) => n.props.accessibilityLabel === label && typeof n.props.onPress === 'function')[0];
}

/** Every string rendered under `node`, joined with spaces. */
export function textIn(node: TestRenderer.ReactTestInstance) {
  return node
    .findAll((n) => typeof n.props.children === 'string')
    .map((n) => n.props.children as string)
    .join(' ');
}
