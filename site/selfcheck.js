import assert from 'node:assert/strict';
import { americanToDecimal, devig, clv, kellyStake, decimalToAmerican } from './odds.js';

const near = (a, b, e = 1e-3) => assert.ok(Math.abs(a - b) < e, `${a} !~ ${b}`);
near(americanToDecimal(-110), 1.9091);
assert.equal(americanToDecimal(150), 2.5);
assert.equal(devig(1.9091, 1.9091), 0.5);
assert.ok(clv(120, -110, -110) > 0);
assert.ok(clv(-130, -110, -110) < 0);
assert.equal(kellyStake(0.5, 2, 100, 0.25, 0.02), 0); // no edge
assert.equal(kellyStake(0.4, 2, 100, 0.25, 0.02), 0); // negative edge never stakes
near(kellyStake(0.9, 2, 100, 0.25, 0.02), 2, 1e-9); // capped at max stake
near(kellyStake(0.52, 2, 100, 0.25, 0.5), 1, 1e-9); // uncapped: f=0.04, *0.25*100
assert.equal(decimalToAmerican(2.5), 150);
assert.equal(decimalToAmerican(1.9091), -110);
console.log('selfcheck ok');
