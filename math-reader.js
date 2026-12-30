const superscriptDigits = '⁰¹²³⁴⁵⁶⁷⁸⁹';
const smallNumbers = ['zero', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine'];
const mathSymbols = {
  '+': 'plus', '-': 'minus', '−': 'minus', '–': 'minus', '±': 'plus or minus',
  '×': 'times', '÷': 'divided by', '/': 'over', '=': 'equals', '≠': 'does not equal',
  '<': 'is less than', '>': 'is greater than', '≤': 'is less than or equal to',
  '≥': 'is greater than or equal to', 'π': 'pi', '∞': 'infinity', '°': 'degrees',
  'º': 'degrees', '√': 'square root of', '∛': 'cube root of',
  '(': 'open parenthesis', ')': 'close parenthesis'
};

// Use exact phrases for packet text that lost its notation during PDF extraction.
const packetSpeechOverrides = new Map([
  ['tossup:packets/high-school/set-01/round10.pdf:18', [
    {display: 'x² – 16y² = 64.', spoken: 'x squared minus sixteen y squared equals sixty four'}
  ]],
  ['tossup:packets/high-school/set-01/round11.pdf:18', [
    {display: 'x² + y² + 10y + 16 = 0.', spoken: 'x squared plus y squared plus ten y plus sixteen equals zero'}
  ]]
]);

function speakMathExpression(expression) {
  // Normalize styled math letters after preserving the distinctions in superscripts.
  const source = expression
    .replace(/³√/g, '∛')
    .replace(/([⁴⁵⁶⁷⁸⁹])√/g, (_, n) => ` ${{'⁴': 'fourth', '⁵': 'fifth', '⁶': 'sixth', '⁷': 'seventh', '⁸': 'eighth', '⁹': 'ninth'}[n]} root of `)
    // An ion charge such as SO₄²⁻ or H⁺ is not a power.
    .replace(/([⁰¹²³⁴⁵⁶⁷⁸⁹]*)([⁺⁻])(?![⁰¹²³⁴⁵⁶⁷⁸⁹ⁿⁱ])/gu, (_, digits, sign) =>
      ` ${[...digits].map(char => superscriptDigits.indexOf(char)).join('')} ${sign === '⁺' ? 'plus' : 'minus'} `)
    .replace(/[⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻ⁿⁱ]+/gu, superscript => {
      const power = [...superscript].map(char => {
        const digit = superscriptDigits.indexOf(char);
        return digit >= 0 ? digit : {'⁺': '+', '⁻': '−', 'ⁿ': 'n', 'ⁱ': 'i'}[char];
      }).join('');
      return `^${power}`;
    })
    .replace(/º/g, '°')
    .normalize('NFKC');
  const parts = source.match(/\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|of|\p{L}{3,}|\p{L}|[^\s]/gu) || [];
  let index = 0;

  function readParts(stopAtClose = false) {
    const words = [];
    while (index < parts.length && !(stopAtClose && parts[index] === ')')) {
      const part = parts[index++];
      if (part === '^') {
        const next = parts[index++];
        if (next === '2' || next === '3') {
          words.push(next === '2' ? 'squared' : 'cubed');
        } else if (next === '(') {
          words.push('to the power of the quantity', readParts(true));
        } else if (next === '-' || next === '−' || next === '+') {
          words.push('to the power of', next === '+' ? 'positive' : 'negative');
          if (index < parts.length && parts[index] !== ')') words.push(speakPart(parts[index++]));
        } else {
          words.push(next ? `to the power of ${speakPart(next)}` : 'to the power of');
        }
      } else if ((part === '√' || part === '∛') && parts[index] === '(') {
        index++;
        words.push(`${mathSymbols[part]} the quantity`, readParts(true));
      } else if (part === '(') {
        words.push('open parenthesis', readParts(true), 'close parenthesis');
      } else {
        words.push(speakPart(part));
      }
    }
    if (stopAtClose && parts[index] === ')') index++;
    return words.join(' ');
  }

  function speakPart(part) {
    if (part === 'π') return 'pi';
    if (/^[a-z]$/i.test(part)) return part.toUpperCase();
    return mathSymbols[part] ?? (/^\d$/.test(part) ? smallNumbers[Number(part)] : part);
  }

  return readParts().replace(/\s+([.,;:?!])/g, '$1');
}

function mathSpeechToken(token, isMath) {
  if (!isMath && (token === '–' || token === '-')) return token;
  if (Object.hasOwn(mathSymbols, token) && !['(', ')'].includes(token)) return mathSymbols[token];
  // Full words, units, and arbitrary letter-digit strings can go to the voice as written.
  const explicitNotation = /[²³⁰¹⁴⁵⁶⁷⁸⁹⁻⁺ⁿⁱ^√∛π∞×÷≤≥≠±°º=<>]/u;
  const fraction = /^\(?[−-]?\d+(?:\.\d+)?\/\d+(?:\.\d+)?[),.?!;:]*$/;
  const algebraicFraction = /^\(?[−-]?[\da-zA-Z]\/[\da-zA-Z][),.?!;:]*$/;
  const coefficient = /^\d+(?:\.\d+)?[a-z][,.?!;:]*$/i;
  const signedNumber = /^[−-]\d+(?:\.\d+)?[,.?!;:]*$/;
  const compactMath = /^(?=.*[+−-])[\dxyz.+−()-]+[,?!;:]*$/i;
  return explicitNotation.test(token) || signedNumber.test(token) || fraction.test(token)
    || (isMath && (algebraicFraction.test(token) || coefficient.test(token) || compactMath.test(token)))
    ? speakMathExpression(token) : token;
}

function questionSpeech(question, start = 0) {
  const key = `${question.phase}:${question.packetId}:${question.packetNumber}`;
  const overrides = [...(question.speechOverrides || []), ...(packetSpeechOverrides.get(key) || [])]
    .map(({display, spoken}) => ({tokens: display.trim().split(/\s+/), spoken}))
    .sort((a, b) => b.tokens.length - a.tokens.length);
  const segments = [];
  let text = '';
  let displayIndex = 0;

  function addSegment(spoken, displayLength) {
    const first = displayIndex;
    displayIndex += displayLength;
    if (displayIndex <= start) return;
    if (text) text += ' ';
    segments.push({offset: text.length, first, end: displayIndex, spoken});
    text += spoken;
  }

  function addText(display) {
    const tokens = display.split(/\s+/);
    for (let i = 0; i < tokens.length;) {
      const override = overrides.find(({tokens: match}) =>
        match.every((token, j) => token === tokens[i + j]));
      if (override) {
        addSegment(override.spoken, override.tokens.length);
        i += override.tokens.length;
        continue;
      }

      // A grouped power or radical can contain spaces, including nested parentheses.
      let end = i + 1;
      const opening = tokens[i].match(/[\^√∛]\(/);
      let expression = tokens[i];
      if (opening || (/[\^√∛]$/.test(expression) && tokens[end]?.startsWith('('))) {
        if (!opening) expression += ` ${tokens[end++]}`;
        let depth = [...expression.slice(expression.search(/[\^√∛]/))]
          .reduce((count, char) => count + (char === '(' ? 1 : char === ')' ? -1 : 0), 0);
        while (depth > 0 && end < tokens.length) {
          const next = tokens[end++];
          expression += ` ${next}`;
          for (const char of next) {
            if (char === '(') depth++;
            if (char === ')') depth--;
          }
        }
        if (depth !== 0) end = i + 1;
      } else if (/[\^√∛]$/.test(expression) && /^\d+(?:\.\d+)?[,.?!;:]*$/.test(tokens[end] || '')) {
        end++;
      }
      // Read a bracketed calculation as one expression, not as broken halves.
      const depthOf = value => [...value].reduce((count, char) => count + (char === '(' ? 1 : char === ')' ? -1 : 0), 0);
      if (end === i + 1 && depthOf(expression) > 0) {
        let last = end;
        while (last < tokens.length && last < i + 12 && depthOf(expression) > 0) expression += ` ${tokens[last++]}`;
        if (depthOf(expression) === 0 && /[=+−×÷^√∛²³⁰¹⁴⁵⁶⁷⁸⁹\/]/.test(expression) && !/\p{L}{4,}/u.test(expression)) end = last;
      }
      const chunk = tokens.slice(i, end);
      const spoken = chunk.length > 1
        ? speakMathExpression(chunk.join(' ').replace(/\^\s+/g, '^'))
        : mathSpeechToken(chunk[0], question.subject === 'Math');
      addSegment(spoken, chunk.length);
      i = end;
    }
  }

  addText(question.q);
  (question.choices || []).forEach((choice, i) => {
    if (text && !/[.?!;:,]$/.test(text)) text += '.'; // pause between choices
    addSegment(`${'WXYZ'[i]},`, 1);
    addText(choice);
  });
  return {text, segments, total: displayIndex};
}

function speechSegmentAt(segments, offset) {
  let low = 0;
  let high = segments.length;
  while (low < high) {
    const mid = Math.floor((low + high) / 2);
    if (segments[mid].offset <= offset) low = mid + 1;
    else high = mid;
  }
  return segments[low - 1];
}
