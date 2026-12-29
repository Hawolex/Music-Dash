# iPod pictures, one per model and colour

87 pictures cut out of `docs/assets/ipod-art/Complete Apple iPod Evolution Chart (1).png`: each iPod alone, on a
transparent background, without the chart's text. They are small (the chart is 2172 px wide): a
classic is about 93 x 153 px, a nano about 35 x 91 px.

## Larger drawings (2026-12-27)

41 of the pictures are no longer cut from the chart: they are larger drawings made for this project
(about 1024 x 1536 px, transparent background), copied here under the same names. They are
`classic-1` to `classic-4`, `classic-6-*`, `classic-7-*`, `photo`, `video-5-*`, `mini-1-*` except pink,
`nano-1-*`, `nano-2-*`, `nano-3-*`, `nano-4-*`, and `nano-6-pink`, `nano-6-black`, `nano-6-silver`.
New names among them: `nano-2-black`, `nano-4-silver`, `nano-4-red`, `nano-6-pink`.
The app serves copies trimmed to the device and scaled to at most 300 x 360 px
(`web/static/img/ipods`).

## Names

`<type>-<generation>[-<colour>].png`, in lower case:

| Part | Values |
|---|---|
| type | `classic`, `photo`, `video`, `mini`, `nano`, `shuffle`, `touch` |
| generation | the number in `ipod_generations.generation`; `photo` has none |
| colour | the colour in `ipod_models.color`, spaces and `&` written as `-` (`space-gray`, `black-slate`). Left out where the model came in one colour only (`classic-1` to `classic-4`, `photo`, `shuffle-1`, `touch-1` to `touch-3`) |

So an iPod looked up as iPod Nano, generation 3, Black is `nano-3-black.png`.

## Where the names differ from the chart

- **Nano 6 and 7:** the chart labels its square touch-screen nanos "Nano 5. gen" a second time and its
  tall ones "Nano 6. gen". They are the nano 6 and the nano 7, and are named so.
- **`shuffle-4-black`:** the chart shows this square clip shuffle under "Shuffle 3. gen". A shuffle 3 is
  the tall one without buttons (`shuffle-3-silver`).
- **`video-5-u2`:** the chart draws it red with a black wheel; the U2 edition is black with a red wheel.
- **Shuffle 4 in yellow, silver, pink and red:** the chart draws them overlapping, so they are copies of the
  whole blue one (`shuffle-4-blue`), recoloured to the colours the chart uses.
- **`nano-5-pink-2`:** the chart has two pink nano 5s.
- **Nano 6 colours:** the frames are almost equally dark in the chart, so `nano-6-black`, `nano-6-silver`,
  `nano-6-black-2`, `nano-6-orange` and `nano-6-orange-2` are a best reading.

Not every colour in the database has a picture: the chart shows a selection (no red or silver nano 4,
no black nano 2, one colour of each classic 1 to 4).
