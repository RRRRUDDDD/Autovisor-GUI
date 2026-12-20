export const REVIEW_DEFAULT_MAX_TIME = 30;
export const PRE_REVIEW_LIMIT_STORAGE_KEY = 'autovisor.preReviewLimitMaxTime';

export function readStoredPreReviewLimit() {
  try {
    if (typeof window === 'undefined' || !window.localStorage) return null;
    const raw = window.localStorage.getItem(PRE_REVIEW_LIMIT_STORAGE_KEY);
    if (raw === null || raw.trim() === '') return null;
    const parsed = Number(raw);
    return Number.isFinite(parsed) && parsed >= 0 ? parsed : null;
  } catch {
    return null;
  }
}

export function writeStoredPreReviewLimit(value) {
  try {
    if (typeof window === 'undefined' || !window.localStorage) return;
    if (value === null || value === undefined) {
      window.localStorage.removeItem(PRE_REVIEW_LIMIT_STORAGE_KEY);
      return;
    }
    const num = Number(value);
    if (Number.isFinite(num) && num >= 0) {
      window.localStorage.setItem(PRE_REVIEW_LIMIT_STORAGE_KEY, String(num));
    }
  } catch {
    // Ignore storage quota or restricted-environment errors.
  }
}

export function clearPreReviewLimit(refStore) {
  if (refStore) refStore.current = null;
  writeStoredPreReviewLimit(null);
}

export function savePreReviewLimit(refStore, value) {
  const num = Number(value);
  const normalized = Number.isFinite(num) && num >= 0 ? num : 0;
  if (refStore) refStore.current = normalized;
  writeStoredPreReviewLimit(normalized);
  return normalized;
}

export function consumePreReviewLimit(refStore) {
  let saved = null;
  if (refStore && refStore.current !== null && refStore.current !== undefined) {
    const num = Number(refStore.current);
    if (Number.isFinite(num) && num >= 0) {
      saved = num;
    }
  }
  if (saved === null) {
    saved = readStoredPreReviewLimit();
  }
  clearPreReviewLimit(refStore);
  return saved;
}
