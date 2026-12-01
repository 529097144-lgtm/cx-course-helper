/* Run with /usr/bin/osascript -l JavaScript mac_ocr.js image.png. */
ObjC.import("Foundation");
ObjC.import("Vision");

function run(args) {
    if (args.length !== 1) {
        throw new Error("缺少图片路径");
    }
    const request = $.VNRecognizeTextRequest.alloc.init;
    request.revision = 3;

    const languageError = Ref();
    const supported = ObjC.deepUnwrap(request.supportedRecognitionLanguagesAndReturnError(languageError));
    const languages = ["zh-Hans", "zh-Hant", "en-US"].filter(
        function (language) { return supported && supported.indexOf(language) !== -1; });
    if (languages.length) {
        request.recognitionLanguages = $(languages);
    }

    const url = $.NSURL.fileURLWithPath($(args[0]));
    const handler = $.VNImageRequestHandler.alloc.initWithURLOptions(url, $.NSDictionary.dictionary);
    const error = Ref();
    if (!handler.performRequestsError($([request]), error)) {
        throw new Error("Vision 无法识别这张图片");
    }
    const results = request.results;
    const lines = [];
    for (let index = 0; index < Number(results.count); index += 1) {
        const observation = results.objectAtIndex(index);
        const candidates = observation.topCandidates(1);
        if (Number(candidates.count) > 0) {
            lines.push(ObjC.unwrap(candidates.objectAtIndex(0).string));
        }
    }
    return JSON.stringify(lines);
}
