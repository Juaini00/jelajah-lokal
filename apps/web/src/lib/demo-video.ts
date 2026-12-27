// The owner's demo video. Put `how-it-works.mp4` and its captions `how-it-works.id.vtt` / `how-it-works.en.vtt` in
// src/assets/demo/ (see docs/operations.md). Until the video and both caption files exist, no player is rendered.
const files = import.meta.glob<string>('../assets/demo/*.{mp4,vtt}', { eager: true, query: '?url', import: 'default' });
const file = (name: string) => files[`../assets/demo/${name}`];

const video = file('how-it-works.mp4');
const captions = { id: file('how-it-works.id.vtt'), en: file('how-it-works.en.vtt') };

export const demoVideo = video && captions.id && captions.en ? { src: video, captions } : undefined;
