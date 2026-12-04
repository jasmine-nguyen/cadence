import { useCallback, useState } from 'react';
import { fetchWeather, WeatherReply } from '@/api/server';
import { useFocusOrForegroundEffect } from '@/features/useFocusOrForegroundEffect';

/**
 * The forecast for a run on `date` (null: none wanted), fetched again each time the screen comes
 * into focus or the app returns to the front, so a changed reminder time or a new day shows. Any
 * failure gives null, so the weather just hides and never puts the screen into an error state. A reply for another date never shows.
 */
export function useWeather(date: string | null): WeatherReply | null {
  const [weather, setWeather] = useState<WeatherReply | null>(null);

  useFocusOrForegroundEffect(
    useCallback(() => {
      if (!date) return;
      let current = true;
      fetchWeather(date).then(
        (reply) => {
          if (current) setWeather(reply);
        },
        () => {
          if (current) setWeather(null);
        },
      );
      return () => {
        current = false;
      };
    }, [date]),
  );

  return weather?.date === date ? weather : null;
}
