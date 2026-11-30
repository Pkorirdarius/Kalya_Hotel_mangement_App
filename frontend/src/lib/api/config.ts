/** Deployment checks for the staff API. Public pages keep their existing fallback. */

import { API_BASE_URL } from './client';

export type StaffApiConfigIssue = 'relative-api' | 'insecure-api' | null;

/**
 * A production bundle with a relative API URL will be rewritten to the SPA
 * shell on Vercel. An http:// backend from an https:// site is blocked as
 * mixed content. Both are deployment mistakes, not user errors.
 */
export function staffApiConfigIssue(): StaffApiConfigIssue {
  if (!import.meta.env.PROD) return null;
  if (API_BASE_URL.startsWith('/')) return 'relative-api';
  if (
    API_BASE_URL.startsWith('http://') &&
    !API_BASE_URL.startsWith('http://localhost') &&
    !API_BASE_URL.startsWith('http://127.0.0.1')
  ) {
    return 'insecure-api';
  }
  return null;
}
