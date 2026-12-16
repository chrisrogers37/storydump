"use client";

import { useSyncExternalStore } from "react";
import { CHECK_DATE_OPTIONS, formatScheduleTime, knownTimeZone, scheduleInstant } from "@/lib/zoned-dates";

function readDeviceZone() {
  try {
    return knownTimeZone(Intl.DateTimeFormat().resolvedOptions().timeZone);
  } catch {
    return null;
  }
}

const subscribe = () => () => {};
const serverZone = () => null;

/** A secondary translation of the same cursor, after the browser supplies a zone. */
export function DeviceCheckTime({ instant, zone }: { instant: string; zone: string }) {
  const deviceZone = useSyncExternalStore(subscribe, readDeviceZone, serverZone);
  const at = scheduleInstant(instant);
  if (!deviceZone || deviceZone === zone || !at) return null;
  return (
    <p>
      On this device ({deviceZone}), {formatScheduleTime(at, deviceZone, CHECK_DATE_OPTIONS)}.
    </p>
  );
}
