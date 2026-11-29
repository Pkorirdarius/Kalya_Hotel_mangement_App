import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import { I18nProvider } from '../i18n-context';
import { HallCarousel } from './HallCarousel';

function renderCarousel() {
  return render(
    <I18nProvider>
      <HallCarousel showQuote />
    </I18nProvider>,
  );
}

describe('HallCarousel', () => {
  it('shows every hall and switches the featured photo', async () => {
    const user = userEvent.setup();
    renderCarousel();

    expect(screen.getByText('Hall 1 of 3')).toBeInTheDocument();
    expect(screen.getByAltText(/Kopoch Hall set up/).className).toContain('opacity-100');
    expect(screen.getByAltText(/Executive Board Room set/).className).toContain('opacity-0');

    await user.click(screen.getByRole('button', { name: 'The Attelo Hall' }));

    expect(screen.getByText('Hall 2 of 3')).toBeInTheDocument();
    expect(screen.getByAltText(/The Attelo Hall set up/).className).toContain('opacity-100');
    expect(screen.getByAltText(/Kopoch Hall set up/).className).toContain('opacity-0');
  });

  it('switches between the photos of the selected hall', async () => {
    const user = userEvent.setup();
    renderCarousel();

    expect(screen.getByAltText(/Kopoch Hall set up/).getAttribute('src')).toBe(
      '/images/hall-kopoch.webp',
    );

    await user.click(screen.getByRole('button', { name: 'Show photo 2' }));

    expect(screen.getByAltText(/Kopoch Hall set up/).getAttribute('src')).toBe(
      '/images/hall-kopoch-2.webp',
    );
  });

  it('cycles through the halls with the arrow controls', async () => {
    const user = userEvent.setup();
    renderCarousel();

    await user.click(screen.getByRole('button', { name: 'Previous hall' }));

    expect(screen.getByText('Hall 3 of 3')).toBeInTheDocument();
    expect(screen.getByAltText(/Executive Board Room set/).className).toContain('opacity-100');
  });
});
