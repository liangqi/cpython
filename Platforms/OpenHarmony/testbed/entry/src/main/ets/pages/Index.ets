import { common } from '@kit.AbilityKit';
import { fileIo as fs } from '@kit.CoreFileKit';
import { zlib } from '@kit.BasicServicesKit';
import { hilog } from '@kit.PerformanceAnalysisKit';
import testbed from 'libtestbed.so';

const DOMAIN = 0x0000;
const TAG = 'python.testbed';

// Copy python.zip out of the HAP and extract it, because the standard library
// and test suite need to be on the file system.
async function extractPython(ctx: common.UIAbilityContext): Promise<string> {
  const home = ctx.filesDir + '/python';
  if (fs.accessSync(home)) {
    fs.rmdirSync(home);
  }
  const zipPath = ctx.filesDir + '/python.zip';
  const data: Uint8Array = await ctx.resourceManager.getRawFileContent('python.zip');
  const file = fs.openSync(zipPath, fs.OpenMode.CREATE | fs.OpenMode.READ_WRITE | fs.OpenMode.TRUNC);
  fs.writeSync(file.fd, data.buffer);
  fs.closeSync(file);
  fs.mkdirSync(home);
  await zlib.decompressFile(zipPath, home);
  fs.unlinkSync(zipPath);
  return home;
}

@Entry
@Component
struct Index {
  @State status: string = 'Starting';

  aboutToAppear(): void {
    const ctx = this.getUIContext().getHostContext() as common.UIAbilityContext;
    extractPython(ctx).then((home: string) => {
      hilog.info(DOMAIN, TAG, 'probe: %{public}s', testbed.probe(home));
      // AppStorage returns an observed proxy, which N-API does not recognize
      // as an array, so copy it into a plain one.
      const args: string[] = [];
      for (const arg of AppStorage.get<string[]>('pythonArgs') ?? ['-m', 'test']) {
        args.push(arg);
      }
      const rc = testbed.run(home, args);
      this.status = rc === 0 ? 'Python is running: see HiLog' : `Failed to start Python (${rc})`;
    }).catch((e: Error) => {
      hilog.error(DOMAIN, TAG, 'setup failed: %{public}s', e.message);
      this.status = 'Setup failed: ' + e.message;
    });
  }

  build() {
    Column() {
      Text(this.status).fontSize(20).margin(24)
    }
    .width('100%')
    .height('100%')
  }
}
