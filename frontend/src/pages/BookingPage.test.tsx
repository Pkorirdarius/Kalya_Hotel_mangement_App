import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ToastProvider } from '../components/ToastProvider';
import { I18nProvider } from '../i18n-context';
import { createQueryClient } from '../lib/query/queryClient';
import { BookingPage } from './BookingPage';

function jsonResponse(status: number, body: unknown) {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: { get: () => 'application/json' },
    json: async () => body,
    text: async () => JSON.stringify(body),
  } as unknown as Response;
}

function renderBookingPage() {
  const client = createQueryClient();
  client.setDefaultOptions({
    queries: { retry: false },
    mutations: { retry: false },
  });
  return render(
    <QueryClientProvider client={client}>
      <I18nProvider>
        <ToastProvider>
          <MemoryRouter initialEntries={['/booking']}>
            <BookingPage />
          </MemoryRouter>
        </ToastProvider>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

const availability = [
  {
    room_type: 'superior',
    name: 'Superior Room',
    available_rooms: 2,
    sleeps: 2,
    fits_guests: true,
    from_price: 8500,
  },
  {
    room_type: 'deluxe',
    name: 'Deluxe Room',
    available_rooms: 5,
    sleeps: 2,
    fits_guests: true,
    from_price: 12800,
  },
  {
    room_type: 'en-suite',
    name: 'En-suite Room',
    available_rooms: 3,
    sleeps: 2,
    fits_guests: true,
    from_price: 18500,
  },
];

function quoteBody() {
  return {
    room_type: 'superior',
    room_type_name: 'Superior Room',
    rate_plan: 'flexible',
    meal_plan: 'breakfast',
    checkin: '2026-12-01',
    checkout: '2026-12-03',
    guests: 2,
    nights: 2,
    currency: 'KES',
    nightly_rates: [],
    // Legacy totals stay in the contract for old clients, but the UI must
    // render only `line_items` and `total`.
    accommodation_total: 12000,
    meal_total: 5000,
    board_total: 14000,
    extra_guest_total: 3000,
    line_items: quoteLineItems(),
    discount_percent: 0,
    discount_total: 0,
    tax_total: 0,
    tax_included: true,
    tax_inclusion_confirmed: false,
    tax_rate_percent: 0,
    total: 17000,
    cancellation_cutoff_hours: 24,
    cancellation_notice_en: noticeEn,
    cancellation_notice_sw: noticeSw,
    free_cancellation_until: null,
    available_rooms: 2,
  };
}

const noticeEn =
  'Free cancellation until 24 hours before check-in. Within 24 hours with notice: 50% of the amount paid is refunded. No-show: no refund.';
const noticeSw =
  'Kughairi bila malipo hadi saa 24 kabla ya kuingia. Ndani ya saa 24 ukiwajulisha: 50% ya kiasi ulicholipa hurejeshwa. Usipofika: hakuna kurejeshewa.';

function quoteLineItems() {
  return [
    {
      kind: 'board',
      label_en: 'Superior Room, Bed & breakfast',
      label_sw: 'Chumba cha Superior, Chumba na kifungua kinywa',
      quantity: 2,
      unit_amount: 7000,
      amount: 14000,
      nights: 2,
      included: false,
    },
    {
      kind: 'extra_guest',
      label_en: 'Extra guest',
      label_sw: 'Mgeni wa ziada',
      quantity: 2,
      unit_amount: 1500,
      amount: 3000,
      guests: 1,
      nights: 2,
      included: false,
    },
  ];
}

const bookingBody = {
  reference: 'WP-2026-0001',
  status: 'pending_payment',
  status_display: 'Pending payment',
  room_type: 'superior',
  room_type_name: 'Superior Room',
  room_type_image: '',
  rate_plan: 'flexible',
  meal_plan: 'breakfast',
  meal_plan_name: 'Breakfast included',
  checkin: '2026-12-01',
  checkout: '2026-12-03',
  nights: 2,
  guests: 2,
  guest_name: 'Amina Otieno',
  first_name: 'Amina',
  last_name: 'Otieno',
  email: 'amina@example.com',
  phone: '0712345678',
  country: 'Kenya',
  accommodation_total: 12000,
  meal_total: 5000,
  board_total: 14000,
  extra_guest_total: 3000,
  line_items: quoteLineItems(),
  discount_total: 0,
  tax_total: 0,
  tax_included: true,
  tax_inclusion_confirmed: false,
  tax_rate_percent: 0,
  total: 17000,
  cancellation_cutoff_hours: 48,
  cancellation_notice_en: noticeEn,
  cancellation_notice_sw: noticeSw,
  can_cancel: true,
  created_at: '2026-11-12T09:00:00Z',
  hold_expires_at: new Date(Date.now() + 20 * 60_000).toISOString(),
  latest_payment: null,
};

function paymentBody(status: 'pending' | 'succeeded' | 'failed') {
  return {
    reference: 'PAY-0001',
    purpose: 'booking',
    purpose_display: 'Booking',
    provider: 'mpesa',
    provider_display: 'M-Pesa',
    status,
    amount: 17000,
    currency: 'KES',
    phone: '0712345678',
    failure_message: status === 'failed' ? 'The request was cancelled.' : '',
    paid_at: status === 'succeeded' ? '2026-11-12T09:05:00Z' : null,
    created_at: '2026-11-12T09:00:00Z',
    instructions: {},
    redirect_url: '',
  };
}

function mockFetch(
  onQuote?: () => Response,
  bookingOverrides: Record<string, unknown> = {},
  availabilityRows = availability,
  settings: { dinner_plan_enabled?: boolean } = {},
  paymentOverrides: Record<string, unknown> = {},
) {
  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? 'GET';

    if (url.includes('/auth/csrf/')) {
      return jsonResponse(200, {});
    }
    if (url.includes('/common/hotel/')) {
      return jsonResponse(200, {
        dinner_plan_enabled: settings.dinner_plan_enabled ?? false,
        cancellation_notice_en: noticeEn,
        cancellation_notice_sw: noticeSw,
        checkin_time: '14:00:00',
        checkout_time: '11:00:00',
        tax_included: true,
        tax_inclusion_confirmed: false,
      });
    }
    if (url.includes('/payments/methods/')) {
      return jsonResponse(200, {
        methods: [],
        bank: { bank_name: 'Test Bank', account_number: '000123' },
        sandbox: true,
      });
    }
    if (url.includes('/bookings/availability/')) {
      return jsonResponse(200, availabilityRows);
    }
    if (url.includes('/bookings/quote/') && method === 'POST') {
      return onQuote ? onQuote() : jsonResponse(200, quoteBody());
    }
    if (url.endsWith('/bookings/') && method === 'POST') {
      return jsonResponse(201, { booking: { ...bookingBody, ...bookingOverrides } });
    }
    if (url.includes('/payments/bookings/') && method === 'POST') {
      return jsonResponse(200, {
        payment: { ...paymentBody('pending'), ...paymentOverrides },
        message: 'Approve the prompt on your phone.',
        sandbox: true,
      });
    }
    if (url.includes('/sandbox-complete/') && method === 'POST') {
      return jsonResponse(200, paymentBody('succeeded'));
    }
    if (url.includes('/payments/') && method === 'GET') {
      return jsonResponse(200, paymentBody('pending'));
    }
    return jsonResponse(404, { detail: `Unhandled ${method} ${url}` });
  });
}

async function reachStepTwo(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole('button', { name: 'Choose a room' }));
  const addGuestDetails = await screen.findByRole('button', {
    name: 'Add guest details',
  });
  await user.click(addGuestDetails);
  await screen.findByLabelText('First name');
}

async function reachStepFour(user: ReturnType<typeof userEvent.setup>) {
  await user.type(screen.getByLabelText('First name'), 'Amina');
  await user.type(screen.getByLabelText('Last name'), 'Otieno');
  await user.type(screen.getByLabelText('Email address'), 'amina@example.com');
  await user.type(screen.getByLabelText('Phone number'), '0712345678');
  await user.click(screen.getByLabelText(/agree to the booking terms/i));
  await user.click(screen.getByRole('button', { name: 'Continue to payment' }));
  await screen.findByRole('button', { name: /pay & confirm booking/i });
}

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('BookingPage', () => {
  it('completes a sandbox booking from availability to confirmation', async () => {
    const fetchMock = mockFetch();
    vi.stubGlobal('fetch', fetchMock);
    const user = userEvent.setup();
    renderBookingPage();

    await reachStepTwo(user);
    await reachStepFour(user);

    expect(screen.getAllByText('KES 17,000').length).toBeGreaterThan(0);

    await user.click(screen.getByRole('button', { name: /pay & confirm booking/i }));

    expect(await screen.findByText('WP-2026-0001')).toBeInTheDocument();
    expect(await screen.findByTestId('payment-countdown')).toHaveTextContent(
      /^\d{2}:\d{2}$/,
    );
    expect(
      await screen.findByRole('button', { name: 'Simulate successful payment' }),
    ).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Simulate successful payment' }));

    expect(await screen.findByText('You are booked.')).toBeInTheDocument();
    expect(screen.getByText('Payment received')).toBeInTheDocument();

    const createCall = fetchMock.mock.calls.find(
      ([input, init]) =>
        String(input).endsWith('/bookings/') && (init?.method ?? 'GET') === 'POST',
    );
    expect(createCall).toBeTruthy();
    const createBody = JSON.parse(String(createCall?.[1]?.body));
    expect(createBody.quote).toMatchObject({
      room_type: 'superior',
      meal_plan: 'breakfast',
      guests: 2,
    });
    expect(createBody).toMatchObject({
      first_name: 'Amina',
      last_name: 'Otieno',
      email: 'amina@example.com',
      consent_privacy: true,
      website: '',
    });
    expect(typeof createBody.form_started_at).toBe('number');
    expect(createBody.client_request_id).toBeTruthy();
  });

  it('shows the server price lines and total in the sidebar', async () => {
    const fetchMock = mockFetch();
    vi.stubGlobal('fetch', fetchMock);
    const user = userEvent.setup();
    renderBookingPage();

    await reachStepTwo(user);

    // The quote the server returned is rendered verbatim. The old invented
    // "Room total" + "Meals" split must not appear anywhere.
    expect(screen.getAllByText('Superior Room, Bed & breakfast').length).toBeGreaterThan(0);
    expect(screen.getAllByText('2 nights x KES 7,000 = 14,000').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Extra guest').length).toBeGreaterThan(0);
    expect(screen.getAllByText('1 x 2 nights x KES 1,500 = 3,000').length).toBeGreaterThan(0);
    expect(screen.getAllByText('KES 17,000').length).toBeGreaterThan(0);
    expect(screen.queryByText('Room total')).toBeNull();
    expect(screen.queryByText('Meals')).toBeNull();
    expect(screen.getAllByText(noticeEn).length).toBeGreaterThan(0);

    const quoteCall = fetchMock.mock.calls.find(
      ([input, init]) =>
        String(input).includes('/bookings/quote/') && (init?.method ?? 'GET') === 'POST',
    );
    expect(quoteCall).toBeTruthy();
    expect(JSON.parse(String(quoteCall?.[1]?.body))).toMatchObject({
      room_type: 'superior',
      meal_plan: 'breakfast',
      guests: 2,
      checkin: expect.any(String),
      checkout: expect.any(String),
    });
  });

  it('makes Payable today follow the chosen payment option', async () => {
    vi.stubGlobal('fetch', mockFetch());
    const user = userEvent.setup();
    renderBookingPage();

    await reachStepTwo(user);
    await reachStepFour(user);

    // M-Pesa and card are paid in full now; the amount is the server total.
    expect(screen.getAllByText('KES 17,000').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Full amount due now').length).toBeGreaterThan(0);

    await user.click(screen.getByRole('radio', { name: /Bank transfer/i }));

    // Bank transfer is not charged today, but the transfer amount shown to the
    // guest is still the full server total.
    expect(screen.getAllByText('KES 0').length).toBeGreaterThan(0);
    expect(screen.getAllByText('KES 17,000').length).toBeGreaterThan(0);
    expect(screen.getAllByText(/Transfer the total shown above/i).length).toBeGreaterThan(0);
  });

  it('fades out a room type missing from the availability response', async () => {
    vi.stubGlobal(
      'fetch',
      mockFetch(undefined, {}, availability.filter((row) => row.room_type !== 'twin')),
    );
    const user = userEvent.setup();
    renderBookingPage();

    await user.click(screen.getByRole('button', { name: 'Choose a room' }));

    const twinRadio = await screen.findByRole('radio', { name: /Twin Room/ });
    await waitFor(() => expect(twinRadio).toBeDisabled());
    expect(screen.getAllByText(/Room not available — choose another room/)).toHaveLength(1);
    expect(screen.getByRole('radio', { name: /Superior Room/ })).toBeEnabled();
  });

  it('hides the unconfirmed dinner plan from guests', async () => {
    vi.stubGlobal('fetch', mockFetch());
    const user = userEvent.setup();
    renderBookingPage();

    await user.click(screen.getByRole('button', { name: 'Choose a room' }));
    await waitFor(() => {
      expect(screen.queryAllByText(/checking availability/i)).toHaveLength(0);
    });

    expect(screen.queryByRole('radio', { name: /Dinner, bed & breakfast/ })).toBeNull();
    expect(screen.getByRole('radio', { name: /Breakfast included/ })).toBeInTheDocument();
  });

  it('uses the same sold-out wording for a zero-availability row', async () => {
    vi.stubGlobal(
      'fetch',
      mockFetch(
        undefined,
        {},
        availability.map((row) =>
          row.room_type === 'twin' ? { ...row, available_rooms: 0 } : row,
        ),
      ),
    );
    const user = userEvent.setup();
    renderBookingPage();

    await user.click(screen.getByRole('button', { name: 'Choose a room' }));

    const twinRadio = await screen.findByRole('radio', { name: /Twin Room/ });
    await waitFor(() => expect(twinRadio).toBeDisabled());
    expect(screen.getByText('Room not available — choose another room')).toBeInTheDocument();
    expect(screen.queryByText(/Fully booked for these dates/i)).not.toBeInTheDocument();
  });

  it('keeps the guest on the room step when the quote is rejected', async () => {
    vi.stubGlobal(
      'fetch',
      mockFetch(() =>
        jsonResponse(422, {
          error: {
            code: 'validation_error',
            message: 'Those dates are no longer available.',
            fields: { checkin: ['Those dates are no longer available.'] },
            request_id: null,
          },
        }),
      ),
    );
    const user = userEvent.setup();
    renderBookingPage();

    await user.click(screen.getByRole('button', { name: 'Choose a room' }));
    await waitFor(() => {
      expect(screen.queryAllByText(/checking availability/i)).toHaveLength(0);
    });
    await user.click(screen.getByRole('button', { name: 'Add guest details' }));

    expect(
      await screen.findByRole('alert'),
    ).toHaveTextContent('Those dates are no longer available.');
    expect(screen.queryByLabelText('First name')).not.toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Add guest details' })).toBeInTheDocument(),
    );
  });

  it('redirects card checkouts to the hosted URL without rendering card fields', async () => {
    const assign = vi.fn();
    vi.stubGlobal('location', { ...window.location, assign });
    vi.stubGlobal(
      'fetch',
      mockFetch(undefined, {}, availability, {}, {
        redirect_url: 'https://pay.example.test/checkout/abc?step=card',
      }),
    );
    const user = userEvent.setup();
    renderBookingPage();

    await reachStepTwo(user);
    await reachStepFour(user);
    await user.click(screen.getByRole('radio', { name: /Card/ }));

    expect(screen.queryByLabelText(/card number/i)).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/cvv/i)).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/expiry/i)).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /pay & confirm booking/i }));

    await waitFor(() =>
      expect(assign).toHaveBeenCalledWith('https://pay.example.test/checkout/abc?step=card'),
    );
    expect(screen.queryByText('You are booked.')).not.toBeInTheDocument();
  });

  it('closes the payment window and hides simulation once the hold expires', async () => {
    vi.stubGlobal(
      'fetch',
      mockFetch(undefined, { hold_expires_at: '2020-01-01T00:00:00Z' }),
    );
    const user = userEvent.setup();
    renderBookingPage();

    await reachStepTwo(user);
    await reachStepFour(user);
    await user.click(screen.getByRole('button', { name: /pay & confirm booking/i }));

    expect(
      await screen.findByText('The payment window has closed'),
    ).toBeInTheDocument();
    expect(screen.queryByTestId('payment-countdown')).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Simulate successful payment' }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Choose another method' }),
    ).not.toBeInTheDocument();
  });
});
