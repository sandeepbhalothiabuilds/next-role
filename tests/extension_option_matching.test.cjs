"use strict";

// DOM-free regression harness for the production option matcher.  It evaluates
// the actual helper functions from content-script.js against lightweight option
// objects so Workday matching behavior stays testable without a browser.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const contentPath = path.resolve(__dirname, "../apps/extension/content-script.js");
const source = fs.readFileSync(contentPath, "utf8");

function sourceLine(prefix) {
  const line = source.split(/\r?\n/).find((candidate) => candidate.startsWith(prefix));
  assert.ok(line, `Missing production helper: ${prefix}`);
  return line;
}

// These helpers are intentionally one-line, dependency-free functions in the
// extension. Evaluating those exact source lines prevents the test from growing
// a second, subtly different implementation of the matching algorithm.
const { optionText, optionScore } = Function([
  sourceLine("const clean="),
  sourceLine("function optionText("),
  sourceLine("function optionKey("),
  sourceLine("function boundedPhrase("),
  sourceLine("function optionScore("),
  "return { optionText, optionScore };",
].join("\n"))();

function option(text, { ariaLabel = null, dataValue = null } = {}) {
  return {
    textContent: text,
    getAttribute(name) {
      if (name === "aria-label") return ariaLabel;
      if (name === "data-value") return dataValue;
      return null;
    },
  };
}

function best(options, desired) {
  return options
    .map((item) => ({ text: optionText(item), score: optionScore(item, desired) }))
    .sort((left, right) => right.score - left.score)[0];
}

// Visible labels must win over opaque framework IDs.
assert.equal(optionText(option("Male", { dataValue: "opaque-8f31" })), "Male");

const genders = ["Select One", "Choose not to Disclose", "Female", "Male"].map(option);
assert.deepEqual(best(genders, "Male"), { text: "Male", score: 100 });
assert.equal(optionScore(option("Female"), "Male"), -1, "Male must never match inside Female");
assert.equal(optionScore(option("Select One"), "Male"), -1, "A placeholder is never an answer");

const ethnicities = [
  "Select One",
  "American Indian or Alaska Native (Not Hispanic or Latino) (United States of America)",
  "Asian (Not Hispanic or Latino) (United States of America)",
  "Black or African American (Not Hispanic or Latino) (United States of America)",
].map(option);
assert.deepEqual(best(ethnicities, "Asian"), {
  text: "Asian (Not Hispanic or Latino) (United States of America)",
  score: 95,
});
assert.equal(optionScore(ethnicities[1], "Asian"), -1, "The first ethnicity is not a fallback");

const veterans = [
  "Select One",
  "I IDENTIFY AS ONE OR MORE OF THE CLASSIFICATIONS OF PROTECTED VETERANS LISTED ABOVE",
  "I IDENTIFY AS A VETERAN, JUST NOT A PROTECTED VETERAN",
  "I AM NOT A VETERAN",
].map(option);
assert.deepEqual(best(veterans, "I am not a veteran"), {
  text: "I AM NOT A VETERAN",
  score: 100,
});
assert.ok(
  optionScore(veterans[1], "I am not a veteran") < 80,
  "Protected-veteran first option must not pass the commit threshold",
);
assert.ok(
  optionScore(veterans[2], "I am not a veteran") < 80,
  "Unprotected-veteran wording is not equivalent to not-a-veteran",
);

// Production selection must be confidence-driven. A virtualized menu can have
// only one option rendered, so candidate count cannot authorize a weak match.
assert.ok(
  !source.includes("ranked.length===1"),
  "chooseCombobox must not select the only visible candidate without a safe score",
);

console.log("Workday option-matching regressions passed");
