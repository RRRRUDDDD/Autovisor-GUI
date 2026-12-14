import { describe, expect, it } from 'vitest';
import {
  DEFAULT_MASTERY_TARGET,
  masteryRecordFor,
  parseProgressPercent,
  resolveCourseBadge,
} from './courseMastery';

describe('parseProgressPercent', () => {
  it('parses common platform formats', () => {
    expect(parseProgressPercent('100%')).toBe(100);
    expect(parseProgressPercent('35.5%')).toBe(35.5);
    expect(parseProgressPercent('已完成')).toBe(100);
    expect(parseProgressPercent('')).toBeNull();
    expect(parseProgressPercent('abc')).toBeNull();
  });
});

describe('resolveCourseBadge', () => {
  it('shows plain progress when resources are not finished', () => {
    const badge = resolveCourseBadge('35%', { percent: 1, target: 100 });
    expect(badge.tone).toBe('neutral');
    expect(badge.label).toBe('进度 35%');
  });

  it('marks warning when resources are done but mastery is low', () => {
    const badge = resolveCourseBadge('100%', { percent: 1, target: 100 });
    expect(badge.tone).toBe('warning');
    expect(badge.label).toBe('资源已完成 · 掌握度 1%');
  });

  it('marks warning when mastery was never recorded', () => {
    const badge = resolveCourseBadge('100%', null);
    expect(badge.tone).toBe('warning');
    expect(badge.label).toContain('掌握度未知');
  });

  it('only marks success when mastery reaches the target', () => {
    const badge = resolveCourseBadge('100%', { percent: 100, target: 100 });
    expect(badge.tone).toBe('success');
    expect(badge.label).toBe('已完成 · 掌握度 100%');
  });

  it('respects custom mastery target', () => {
    const badge = resolveCourseBadge('100%', { percent: 80, target: 80 });
    expect(badge.tone).toBe('success');
  });

  it('uses default target when record has none', () => {
    const badge = resolveCourseBadge('100%', { percent: 60 });
    expect(badge.tone).toBe('warning');
    expect(DEFAULT_MASTERY_TARGET).toBe(100);
  });
});

describe('masteryRecordFor', () => {
  it('looks up by exact course url', () => {
    const payload = { courses: { 'https://a/course': { percent: 12 } } };
    expect(masteryRecordFor(payload, 'https://a/course')).toEqual({ percent: 12 });
    expect(masteryRecordFor(payload, 'https://a/other')).toBeNull();
    expect(masteryRecordFor(null, 'https://a/course')).toBeNull();
  });
});