import assert from 'node:assert/strict';
import { it } from 'vitest';
import { mergeTimeline, timelineToMessages } from './timeline';

it('timeline merge is id-idempotent and replays map actions correctly', () => {
  const guardrailEvent = {
    id: 'guardrail-1',
    kind: 'tool',
    tool_type: 'guardrail',
    status: 'error',
    detail: '执行预算已耗尽：agent_steps 超过上限 1',
    timestamp: '2026-06-08T10:00:00.000Z',
    guardrail: {
      kind: 'budget',
      code: 'agent_steps_budget_exhausted',
      message: '执行预算已耗尽：agent_steps 超过上限 1',
    },
  };

  const replayed = mergeTimeline(
    [{ id: 'user-1', kind: 'user', content: '加载边界', timestamp: '2026-06-08T09:59:00.000Z' }],
    [guardrailEvent],
  );

  assert.equal(replayed.length, 2);
  assert.deepEqual(mergeTimeline(replayed, [guardrailEvent]), replayed);

  const messages = timelineToMessages(replayed);
  const assistant = messages.find((message) => message.role === 'assistant');
  assert.ok(assistant);
  const part = (assistant as any).parts[0];
  assert.equal(part.kind, 'tool');
  assert.equal(part.toolType, 'guardrail');
  assert.equal(part.status, 'error');
  assert.match(part.detail, /预算/);

  const firstMapAction = {
    id: 'map-load-boundary',
    kind: 'map_action',
    action: {
      type: 'load_geojson_layer',
      layerId: 'haidian-boundary',
      layerName: '海淀区边界',
      source: { kind: 'url', url: '/data/ai-webgis-agent/haidian-boundary.geojson' },
      style: { strokeColor: '#14B8A6', fillColor: '#0F766E', strokeWidth: 3, fillOpacity: 0.28 },
    },
  };
  const replacementMapAction = {
    ...firstMapAction,
    action: { ...firstMapAction.action, layerName: '海淀区边界（重放）' },
  };

  const timelineWithMapAction = mergeTimeline(replayed, [firstMapAction]);
  const replayMerged = mergeTimeline(timelineWithMapAction, [replacementMapAction]);
  const mapActions = replayMerged.filter((entry) => entry.kind === 'map_action');
  assert.equal(mapActions.length, 1);
  assert.equal((mapActions[0] as any).action.layerName, '海淀区边界（重放）');
  assert.equal(
    timelineToMessages(replayMerged).some(
      (message) =>
        message.role === 'assistant' &&
        message.parts.some((item) => item.kind === 'tool' && item.id === 'map-load-boundary'),
    ),
    false,
  );
});
