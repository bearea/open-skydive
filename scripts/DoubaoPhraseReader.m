// Load only the disposable snapshot supplied by the Brain. Never open the live IME database.
#import <Foundation/Foundation.h>
#include <dlfcn.h>

@protocol PhraseReader
- (void)launchEngine:(NSInteger)mode sysDictPath:(NSString *)sys userDictPath:(NSString *)user;
- (void *)zhEngine;
- (NSArray *)getASRUserWords;
@end

int main(void) {
    @autoreleasepool {
        NSString *folder = [NSFileManager.defaultManager.currentDirectoryPath stringByAppendingString:@"/snapshot/"];
        if (![NSFileManager.defaultManager fileExistsAtPath:
                [folder stringByAppendingPathComponent:@"engine_storage.leveldb/CURRENT"]]) return 1;
        NSString *base = @"/Library/Input Methods/DoubaoIme.app/Contents/Frameworks/OimeEngine.framework/";
        NSString *library = [base stringByAppendingString:@"OimeEngine"];
        if (!dlopen(library.fileSystemRepresentation, RTLD_NOW | RTLD_LOCAL)) return 2;
        id<PhraseReader> engine = [NSClassFromString(@"ImeEngine") new];
        if (!engine) return 3;
        @try {
            [engine launchEngine:0
                     sysDictPath:[base stringByAppendingString:@"Resources/OimeEngineResources.bundle/"]
                    userDictPath:folder];
            if (![engine zhEngine]) return 4;
            NSArray *candidates = [engine getASRUserWords];
            if (![candidates isKindOfClass:NSArray.class]) return 5;
            NSMutableArray *words = [NSMutableArray array];
            for (NSDictionary *entry in candidates) {
                NSString *word = entry[@"word"], *kind = entry[@"class"];
                if (![word isKindOfClass:NSString.class] || ![kind isKindOfClass:NSString.class]) continue;
                NSMutableDictionary *hint = [@{@"word":word, @"class":kind} mutableCopy];
                if ([entry[@"frequency"] isKindOfClass:NSNumber.class]) hint[@"frequency"] = entry[@"frequency"];
                [words addObject:hint];
            }
            NSData *json = [NSJSONSerialization dataWithJSONObject:words options:0 error:nil];
            if (!json || fwrite(json.bytes, 1, json.length, stdout) != json.length) return 8;
        } @catch (NSException *exception) {
            return 9;
        }
    }
    return 0;
}
