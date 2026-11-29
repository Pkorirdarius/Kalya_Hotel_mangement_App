import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';

import { I18nProvider } from '../i18n-context';
import { FacilitiesPage } from './FacilitiesPage';

function renderFacilities() {
  return render(
    <I18nProvider>
      <MemoryRouter initialEntries={['/facilities']}>
        <FacilitiesPage />
      </MemoryRouter>
    </I18nProvider>,
  );
}

describe('facilities parking gallery', () => {
  it('lets guests switch between the parking photos', async () => {
    const user = userEvent.setup();
    renderFacilities();

    expect(screen.getByAltText(/secure parking area/i).getAttribute('src')).toBe(
      '/images/hero-parking.webp',
    );

    await user.click(screen.getByRole('button', { name: 'Show parking photo 2' }));

    expect(screen.getByAltText(/secure parking area/i).getAttribute('src')).toBe(
      '/images/hero-parking-2.webp',
    );
  });
});
