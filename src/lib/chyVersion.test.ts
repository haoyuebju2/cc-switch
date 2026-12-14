import { expect, it } from "vitest";
import { chyVersion } from "./chyVersion";

it("displays CHY revisions and preserves other versions", () => {
  expect(chyVersion("4.0.53+1")).toBe("4.0.53.1");
  expect(chyVersion("4.0.54+12")).toBe("4.0.54.12");
  expect(chyVersion("4.0.54")).toBe("4.0.54");
  expect(chyVersion("4.0.54.1")).toBe("4.0.54.1");
  expect(chyVersion("4.0.54-beta.1")).toBe("4.0.54-beta.1");
});
