// Read a disposable copy only. Do not open the active IME database or emit
// account metadata, shortcut codes, identifiers, or other learned words.
#import <Foundation/Foundation.h>
#include <dlfcn.h>

@protocol PhraseReader
- (void)launchEngine:(NSInteger)mode sysDictPath:(NSString *)sys userDictPath:(NSString *)user;
- (void *)zhEngine;
- (unsigned)getCommonPhraseTotalCount;
- (NSArray *)managedCommonPhrasesFromOffset:(unsigned)start size:(unsigned)count;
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
            unsigned count = [engine getCommonPhraseTotalCount];
            NSMutableArray *words = [NSMutableArray array];
            while (words.count < count) {
                NSArray *items = [engine managedCommonPhrasesFromOffset:(unsigned)words.count size:64];
                if (!items.count) return 5;
                for (id item in items) {
                    id word = [item valueForKey:@"content"];
                    if (![word isKindOfClass:NSString.class]) return 6;
                    [words addObject:word];
                }
            }
            if (words.count != count) return 7;
            NSData *json = [NSJSONSerialization dataWithJSONObject:words options:0 error:nil];
            if (!json || fwrite(json.bytes, 1, json.length, stdout) != json.length) return 8;
        } @catch (NSException *exception) {
            return 9;
        }
    }
    return 0;
}
