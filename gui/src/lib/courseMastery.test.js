import { describe, expect, it } from 'vitest';
import {
  DEFAULT_MASTERY_TARGET,
  masteryRecordFor,
  parseProgressPercent,
  resolveCourseBadges,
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

describe('resolveCourseBadges', () => {
  it('shows neutral progress + unknown mastery while resources are unfinished', () => {
    const badges = resolveCourseBadges('35%', null);
    expect(badges.resource.tone).toBe('neutral');
    expect(badges.resource.label).toBe('进度 35%');
    expect(badges.mastery.tone).toBe('neutral');
    expect(badges.mastery.label).toBe('掌握度未知');
    expect(badges.completed).toBe(false);
  });

  it('splits: green resource badge + orange unknown mastery badge', () => {
    const badges = resolveCourseBadges('100%', null);
    expect(badges.resource.tone).toBe('success');
    expect(badges.resource.label).toBe('资源已完成');
    expect(badges.mastery.tone).toBe('neutral');
    expect(badges.mastery.label).toBe('掌握度未知');
    expect(badges.completed).toBe(false);
  });

  it('keeps mastery orange when recorded but below target', () => {
    const badges = resolveCourseBadges('100%', { percent: 1, target: 100 });
    expect(badges.resource.tone).toBe('success');
    expect(badges.mastery.tone).toBe('neutral');
    expect(badges.mastery.label).toBe('掌握度 1%');
    expect(badges.completed).toBe(false);
  });

  it('marks both green only when mastery reaches target', () => {
    const badges = resolveCourseBadges('100%', { percent: 100, target: 100 });
    expect(badges.resource.tone).toBe('success');
    expect(badges.mastery.tone).toBe('success');
    expect(badges.mastery.label).toBe('掌握度 100%');
    expect(badges.completed).toBe(true);
  });

  it('respects custom mastery target', () => {
    const badges = resolveCourseBadges('100%', { percent: 80, target: 80 });
    expect(badges.mastery.tone).toBe('success');
  });

  it('uses default target when record has none', () => {
    const badges = resolveCourseBadges('100%', { percent: 60 });
    expect(badges.mastery.tone).toBe('neutral');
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