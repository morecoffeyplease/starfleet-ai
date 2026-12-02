export function stripTerminalControls(value) {
  return String(value).replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f]/g, "");
}

export function writeHuman(value, stream = process.stdout) {
  stream.write(stripTerminalControls(value));
}
