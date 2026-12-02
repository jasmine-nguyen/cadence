import { useEffect, useState } from 'react';
import { fetchWeather, WeatherReply } from '@/api/server';

/**
 * The forecast for a run on `date` (null: none wanted). Any failure gives null, so the weather
 * just hides and never puts the screen into an error state. A reply for an old date is dropped.
 */
export function useWeather(date: string | null): WeatherReply | null {
  const [weather, setWeather] = useState<WeatherReply | null>(null);

  useEffect(() => {
    setWeather(null);
    if (!date) return;
    let current = true;
    fetchWeather(date).then(
      (reply) => {
        if (current) setWeather(reply);
      },
      () => {},
    );
    return () => {
      current = false;
    };
  }, [date]);

  return weather;
}
