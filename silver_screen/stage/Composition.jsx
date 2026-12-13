// Optional Remotion entry point. The transparent layer contains no footage.
import React from 'react';
import {AbsoluteFill, Composition, registerRoot, useCurrentFrame} from 'remotion';
import {atFrame} from './adapters.mjs';
import plan from './timeline.json';

export function Cue({frame}) {
  const {beat, light} = atFrame(plan, frame);
  const shot = plan.shots.find(s => frame / plan.fps < s.end) ?? plan.shots.at(-1);
  return <AbsoluteFill style={{padding: 60, color: '#fff6e1', fontFamily: 'sans-serif'}}>
    <div style={{background: '#111a29ee', borderRadius: 20, padding: 28,
                 borderLeft: '10px solid #ffbe76', alignSelf: 'flex-start'}}>
      <div style={{color: '#ffbe76', fontSize: 24, letterSpacing: 3}}>ROUND 01　/　BEAT {beat}</div>
      <div style={{fontSize: 54, fontWeight: 700, padding: '8px 0 14px'}}>{shot.move}</div>
      <div style={{height: 5, width: (10 + 90 * light)+'%', background: '#ffbe76'}}/>
    </div>
  </AbsoluteFill>;
}

function Overlay() {
  return <Cue frame={useCurrentFrame()}/>;
}

export const Entry = () => <Composition id="DanceCues" component={Overlay}
  width={1080} height={1920} fps={plan.fps} durationInFrames={plan.frames.length}/>;
registerRoot(Entry);
