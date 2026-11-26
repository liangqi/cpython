import { AbilityConstant, UIAbility, Want } from '@kit.AbilityKit';
import { hilog } from '@kit.PerformanceAnalysisKit';
import { window } from '@kit.ArkUI';
import { util } from '@kit.ArkTS';

const DOMAIN = 0x0000;
const TAG = 'python.testbed';

export default class EntryAbility extends UIAbility {
  onCreate(want: Want, launchParam: AbilityConstant.LaunchParam): void {
    // Python's command line is passed by the test runner as a base64-encoded
    // JSON array of strings, because it goes through the device's shell:
    // `aa start ... --ps args <base64>`.
    let args: string[] = ['-m', 'test', '-W', '-uall'];
    const param = want.parameters?.['args'];
    if (typeof param === 'string' && param.length > 0) {
      const bytes = new util.Base64Helper().decodeSync(param);
      args = JSON.parse(new util.TextDecoder('utf-8').decodeToString(bytes)) as string[];
    }
    AppStorage.setOrCreate<string[]>('pythonArgs', args);
    hilog.info(DOMAIN, TAG, 'args: %{public}s', JSON.stringify(args));
  }

  onWindowStageCreate(windowStage: window.WindowStage): void {
    windowStage.loadContent('pages/Index', (err) => {
      if (err.code) {
        hilog.error(DOMAIN, TAG, 'loadContent failed: %{public}s', JSON.stringify(err));
      }
    });
  }
}
