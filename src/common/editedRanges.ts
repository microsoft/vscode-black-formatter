import { patchCoordinates } from '@mattbusel/throng-review/coordinates';

export function editedRanges(patch: string): { first: number; last: number }[] {
    const ranges: { first: number; last: number }[] = [];
    for (const row of patchCoordinates(patch)) {
        if (row.type !== 'added') {
            continue;
        }
        const line = row.newLine - 1;
        const previous = ranges[ranges.length - 1];
        if (previous && previous.last + 1 === line) {
            previous.last = line;
        } else {
            ranges.push({ first: line, last: line });
        }
    }
    return ranges;
}
