/** Tab/app badge count for new bookings. No-ops where the API is unavailable. */

interface BadgeNavigator extends Navigator {
  setAppBadge?: (contents?: number) => Promise<void>;
  clearAppBadge?: () => Promise<void>;
}

export function setPendingBadge(count: number): void {
  if (typeof navigator === 'undefined') return;
  const badgeNavigator = navigator as BadgeNavigator;

  if (count > 0) {
    void badgeNavigator.setAppBadge?.(count).catch(() => undefined);
  } else {
    void badgeNavigator.clearAppBadge?.().catch(() => undefined);
  }
}
