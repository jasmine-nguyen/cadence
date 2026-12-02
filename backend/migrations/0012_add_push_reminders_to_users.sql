-- The phone's Expo push token (saved by the app when the reminder is on, cleared on sign-out). Never returned or logged.
ALTER TABLE users ADD COLUMN push_token TEXT;
-- Her local date (YYYY-MM-DD) the daily reminder last went out: claimed before sending, so it goes once a day.
ALTER TABLE users ADD COLUMN reminder_sent_on TEXT;
