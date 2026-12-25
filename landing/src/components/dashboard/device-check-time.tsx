"use client";

import { useMemo, useSyncExternalStore } from "react";
import { CHECK_DATE_OPTIONS, formatScheduleTime, knownTimeZone, sameClock, scheduleInstant } from "@/lib/zoned-dates";

/** The time zone the browser gives for this device. Null where it gives none, or one that is no zone. */
export function readDeviceZone() {
  try {
    return knownTimeZone(Intl.DateTimeFormat().resolvedOptions().timeZone);
  } catch {
    return null;
  }
}

const subscribe = () => () => {};
const serverZone = () => null;

/** This device's zone when it is on another clock than `zone`'s. Null until the browser supplies one. */
export function useOtherDeviceZone(zone: string) {
  const deviceZone = useSyncExternalStore(subscribe, readDeviceZone, serverZone);
  // Two names for one clock are compared day by day, too much work for every keystroke in a form.
  return useMemo(() => deviceZone && !sameClock(deviceZone, zone) ? deviceZone : null, [deviceZone, zone]);
}

/** A secondary translation of the same cursor, after the browser supplies a zone. */
export function DeviceCheckTime({ instant, zone }: { instant: string; zone: string }) {
  const deviceZone = useOtherDeviceZone(zone);
  const at = scheduleInstant(instant);
  if (!deviceZone || !at) return null;
  return (
    <p>
      On this device ({deviceZone}), {formatScheduleTime(at, deviceZone, CHECK_DATE_OPTIONS)}.
    </p>
  );
}
