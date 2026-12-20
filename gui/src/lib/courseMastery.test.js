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
    expect(parseProgressPercent(null)).toBeNull();
    expect(parseProgressPercent(undefined)).toBeNull();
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

  it('splits AI-smart course: green resource badge + neutral unknown mastery badge', () => {
    const badges = resolveCourseBadges('100%', null);
    expect(badges.resource.tone).toBe('success');
    expect(badges.resource.label).toBe('资源已完成');
    expect(badges.mastery.tone).toBe('neutral');
    expect(badges.mastery.label).toBe('掌握度未知');
    expect(badges.completed).toBe(false);
  });

  it('keeps 已完成 label for non-AI-smart courses at 100%', () => {
    const badges = resolveCourseBadges('100%', null, { isMasteryCourse: false });
    expect(badges.resource.tone).toBe('success');
    expect(badges.resource.label).toBe('已完成');
    expect(badges.completed).toBe(true);
  });

  it('keeps mastery neutral when recorded but incomplete', () => {
    const badges = resolveCourseBadges('100%', { percent: 1, done: 1, total: 100, target: 100 });
    expect(badges.resource.tone).toBe('success');
    expect(badges.mastery.tone).toBe('neutral');
    expect(badges.mastery.label).toBe('掌握度 1%');
    expect(badges.mastery.title).toContain('1/100');
    expect(badges.mastery.title).toContain('单点目标 100%');
    expect(badges.completed).toBe(false);
  });

  it('does NOT mark green when custom target=80 and only 8/10 nodes passed (percent=80)', () => {
    const withCounts = resolveCourseBadges('100%', {
      percent: 80,
      done: 8,
      total: 10,
      target: 80,
    });
    expect(withCounts.mastery.tone).toBe('neutral');
    expect(withCounts.mastery.label).toBe('掌握度 80%');
    expect(withCounts.mastery.title).toContain('8/10');
    expect(withCounts.mastery.title).toContain('单点目标 80%');
    expect(withCounts.completed).toBe(false);

    // Even when total is omitted, percent=80 with target=80 is NOT 100% node pass-rate
    const withoutCounts = resolveCourseBadges('100%', { percent: 80, target: 80 });
    expect(withoutCounts.mastery.tone).toBe('neutral');
    expect(withoutCounts.completed).toBe(false);
  });

  it('marks green when done >= total regardless of custom per-KP target', () => {
    const badges = resolveCourseBadges('100%', {
      percent: 100,
      done: 10,
      total: 10,
      target: 80,
    });
    expect(badges.resource.tone).toBe('success');
    expect(badges.mastery.tone).toBe('success');
    expect(badges.mastery.label).toBe('掌握度 100%');
    expect(badges.mastery.title).toContain('10 个知识点');
    expect(badges.mastery.title).toContain('单点目标 80%');
    expect(badges.completed).toBe(true);
  });

  it('marks green when total is absent and masteryPct >= 100', () => {
    const badges = resolveCourseBadges('100%', { percent: 100, target: 80 });
    expect(badges.mastery.tone).toBe('success');
    expect(badges.completed).toBe(true);
  });

  it('does NOT mark green when done < total even if rounded percent is 100', () => {
    const badges = resolveCourseBadges('100%', {
      percent: 100,
      done: 99,
      total: 100,
      target: 80,
    });
    expect(badges.mastery.tone).toBe('neutral');
    expect(badges.completed).toBe(false);
  });

  it('rejects null, empty string, and boolean numeric coercions', () => {
    for (const badRecord of [
      { percent: null, target: null },
      { percent: '', target: '' },
      { percent: '   ', target: '   ' },
      { percent: false, target: false },
      { percent: true, target: true },
      { percent: undefined, done: null, total: null, target: null },
    ]) {
      const badges = resolveCourseBadges('100%', badRecord);
      expect(badges.mastery.tone).toBe('neutral');
      expect(badges.mastery.label).toBe('掌握度未知');
      expect(badges.completed).toBe(false);
    }

    // Valid percent=0 with null target must NOT coerce target=null to 0 and turn green
    const zeroPctNullTarget = resolveCourseBadges('100%', { percent: 0, target: null });
    expect(zeroPctNullTarget.mastery.tone).toBe('neutral');
    expect(zeroPctNullTarget.mastery.label).toBe('掌握度 0%');
    expect(zeroPctNullTarget.mastery.title).toContain(`单点目标 ${DEFAULT_MASTERY_TARGET}%`);
    expect(zeroPctNullTarget.completed).toBe(false);
  });

  it('uses default target when record has none', () => {
    const badges = resolveCourseBadges('100%', { percent: 60 });
    expect(badges.mastery.tone).toBe('neutral');
    expect(DEFAULT_MASTERY_TARGET).toBe(100);
  });
});

describe('masteryRecordFor', () => {
  it('looks up by trimmed course url', () => {
    const payload = { courses: { 'https://a/course': { percent: 12 } } };
    expect(masteryRecordFor(payload, 'https://a/course')).toEqual({ percent: 12 });
    expect(masteryRecordFor(payload, '  https://a/course  ')).toEqual({ percent: 12 });
    expect(masteryRecordFor(payload, '   ')).toBeNull();
    expect(masteryRecordFor(payload, 'https://a/other')).toBeNull();
    expect(masteryRecordFor(null, 'https://a/course')).toBeNull();
  });
});