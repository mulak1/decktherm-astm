import { initHotwashFeedback } from '/js/hotwash_client.js';

initHotwashFeedback({
  endpoint: '/api/feedback',
  frictionEventName: 'decktherm:friction',
  enableExitIntent: false,
  prompts: {
    parse_error: 'CAD floorplan or thermal preview hit a snag? Tell us what broke in one line.',
    checkout_canceled: 'Paused checkout? Tell us what stopped you in one line.',
    rage_click: 'Something not responding? Tell us what you expected to happen.',
  },
});
